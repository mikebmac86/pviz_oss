# SPDX-License-Identifier: AGPL-3.0-only
"""Rate-limit identity: which client a counter belongs to, and its key.

Intended topology: Cloudflare -> Caddy -> FastAPI. Caddy trusts only Cloudflare's
ranges, takes the visitor from CF-Connecting-IP, and REPLACES X-Forwarded-For with that
one address (deploy/caddy/Caddyfile.model, `header_up X-Forwarded-For {client_ip}`).
The API trusts X-Forwarded-For only when the TCP peer is a trusted proxy (Caddy).

PVIZ_TRUSTED_PROXY_CIDRS (P2a, AP-A02-04)
    Comma-separated networks whose X-Forwarded-For is believed. Default: loopback and
    the private ranges (the Docker network Caddy reaches the API on; the API publishes
    no port). Any other peer - a client reaching the API directly - is identified by
    its own address and its forwarding headers are ignored. Set it to Caddy's network
    (or address) to narrow it further; "" trusts nobody.

PVIZ_RATE_LIMIT_CLIENT_IP (SEC-5; default changed in P2a)
    xff-last   (default) the last entry the trusted proxy forwarded: with the Caddy rule,
               the single address Caddy set. Not client-selectable.
    xff-first  the first entry (fastapi-limiter's behaviour). Client-supplied unless the
               edge overwrites the header; kept only as an explicit rollback setting.

PVIZ_RATE_LIMIT_ROUTE_KEYS (A1; default changed in P2a)
    1 (default) <ip>:<method>:<route template>:<times>/<window>: one counter per
                limiter, per route, per client.
    0           IGNORED since 2026-12-09 (logged at start-up): it selected fastapi-limiter's
                own key code, which crashes (500 on every limited route) under FastAPI
                0.162's included-router entries; route keys apply regardless.

PVIZ_SLICE_RATE_LIMIT (A3)
    unset (default) POST /api/slices has no limit.
    "30/60,500/86400"  per-user limits: <times>/<seconds>, comma-separated.

IPv6 (PVIZ-RELAUNCH-009): route counters key an IPv6 client by its /64 network
(rate_limit_subject), because one subscriber usually holds a whole /64 and could otherwise
rotate addresses inside it to reset every counter. IPv4 clients are keyed by address.

Every 429 is logged as a security_event "rate_limited" with the route and the client's
network prefix (services/security_events.py).
"""

# No `from __future__ import annotations` here: FastAPI resolves the parameter types
# of a callable instance's __call__ only from real (non-string) annotations.
import ipaddress
import logging
import os
from typing import Callable

from fastapi import Depends, Request, Response
from fastapi_limiter import FastAPILimiter
from fastapi_limiter.depends import RateLimiter
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import NoScriptError
from redis.exceptions import TimeoutError as RedisTimeoutError

from services.api_errors import ApiError

DEFAULT_TRUSTED_PROXY_CIDRS = "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"

CLIENT_IP_SOURCE = os.getenv("PVIZ_RATE_LIMIT_CLIENT_IP", "xff-last").strip().lower()
ROUTE_KEYS = os.getenv("PVIZ_RATE_LIMIT_ROUTE_KEYS", "1").strip().lower() in ("1", "true", "yes", "on")
if CLIENT_IP_SOURCE not in ("xff-first", "xff-last"):
    raise RuntimeError(f"PVIZ_RATE_LIMIT_CLIENT_IP must be xff-first or xff-last, not {CLIENT_IP_SOURCE!r}")
if not ROUTE_KEYS:
    logging.getLogger(__name__).warning(
        "PVIZ_RATE_LIMIT_ROUTE_KEYS=0 is ignored: route-template keys always apply (the library's own keying "
        "crashes under this FastAPI)")


def _parse_networks(spec: str) -> tuple:
    nets = []
    for part in spec.split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                raise RuntimeError(f"PVIZ_TRUSTED_PROXY_CIDRS: not a network: {part!r}") from None
    return tuple(nets)


TRUSTED_PROXIES = _parse_networks(os.getenv("PVIZ_TRUSTED_PROXY_CIDRS", DEFAULT_TRUSTED_PROXY_CIDRS))


def _ip(value: str):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def is_trusted_proxy(host: str | None) -> bool:
    ip = _ip(host or "")
    if ip is None:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in TRUSTED_PROXIES if net.version == ip.version)


def rate_limit_subject(address: str) -> str:
    """The identity a rate-limit counter is kept for: an IPv4 address as is (IPv4-mapped IPv6
    included), an IPv6 address as its /64 network; anything else unchanged."""
    ip = _ip(address or "")
    if ip is None:
        return address
    if ip.version == 6 and ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def client_ip(request: Request) -> str:
    """The client a rate-limit counter belongs to.

    X-Forwarded-For is used only when the TCP peer is a trusted proxy, and only an entry
    that parses as an IP address. Otherwise the peer address itself is the identity.
    """
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded and is_trusted_proxy(peer):
        hops = [h.strip() for h in forwarded.split(",") if h.strip()]
        if hops:
            chosen = _ip(hops[-1] if CLIENT_IP_SOURCE == "xff-last" else hops[0])
            if chosen is not None:
                return str(chosen)
    return peer


async def identifier(request: Request) -> str:
    """FastAPILimiter's global identifier: same shape as its default_identifier."""
    return client_ip(request) + ":" + request.scope["path"]


async def _hit(key: str, times: int, milliseconds: int) -> int:
    redis = FastAPILimiter.redis
    try:
        return await redis.evalsha(FastAPILimiter.lua_sha, 1, key, str(times), str(milliseconds))
    except NoScriptError:
        FastAPILimiter.lua_sha = await redis.script_load(FastAPILimiter.lua_script)
        return await redis.evalsha(FastAPILimiter.lua_sha, 1, key, str(times), str(milliseconds))


log = logging.getLogger("pviz.rate_limit")
# The limiter's store (Valkey) unreachable or not answering in time.
LIMITER_STORE_ERRORS = (RedisConnectionError, RedisTimeoutError, OSError)


def limiter_unavailable(request: Request, fail_open: bool) -> None:
    """Limiter store outage. fail_open: let the request through (a route whose authoritative
    limits are the PostgreSQL quotas and admission, i.e. job and slice submission); otherwise
    refuse with a stable 503 instead of an unhandled 500 (authentication, contact)."""
    log.warning("rate limiter store unavailable on %s %s (%s)", request.method, request.scope.get("path"),
                "allowed: authoritative limits are in the database" if fail_open else "refused")
    if not fail_open:
        raise ApiError(503, "rate_limit_unavailable", "Temporarily unavailable. Try again shortly.", retry_after=30)


def consume_user_budget(name: str, env_var: str, default: str, user_id) -> None:
    """Spend one unit of a per-user budget for handlers that mint presigned download URLs
    (storage egress is the cost). `env_var` is "times/seconds[,times/seconds]", else `default`;
    an empty value disables it. Fixed windows in Valkey (INCR + EXPIRE NX in one pipeline, as
    services/auth_guard.py). Per user, never per client address, so it holds behind a shared
    proxy address. Call it only once the request is otherwise valid (a 404/410 spends nothing).
    Over budget: 429 rate_limited with Retry-After. Store unavailable: allowed, like the other
    per-user limiters (the authoritative limits are the quotas and admission in PostgreSQL)."""
    from jobs_queue import redis_conn
    from services.security_events import security_event

    for times, seconds in _parse_limits(os.getenv(env_var, default)):
        key = f"{FastAPILimiter.prefix}:budget:{name}:{user_id}:{times}/{seconds}"
        try:
            pipe = redis_conn.pipeline()
            pipe.incr(key)
            pipe.expire(key, seconds, nx=True)
            if int(pipe.execute()[0]) <= times:
                continue
            retry_after = max(int(redis_conn.ttl(key)), 1)
        except LIMITER_STORE_ERRORS:
            log.warning("download budget store unavailable for %s (allowed)", name)
            return
        security_event("download_budget_exhausted", budget=name, window_seconds=seconds, retry_after=retry_after)
        raise ApiError(429, "rate_limited", "Too many download-link requests. Try again later.",
                       retry_after=retry_after)


class RouteRateLimiter(RateLimiter):
    """fastapi-limiter's RateLimiter, keyed by route template when ROUTE_KEYS is on.
    fail_open: see limiter_unavailable."""

    def __init__(self, *args, fail_open: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fail_open = fail_open

    async def __call__(self, request: Request, response: Response):
        try:
            return await self._limit(request, response)
        except LIMITER_STORE_ERRORS:
            return limiter_unavailable(request, self.fail_open)

    async def _limit(self, request: Request, response: Response):
        if not FastAPILimiter.redis:
            raise Exception("You must call FastAPILimiter.init in startup event of fastapi!")
        # Always route-template keys. fastapi-limiter 0.1.6's own __call__ (the old ROUTE_KEYS=0
        # path) walks request.app.routes reading `.path`, which FastAPI 0.162's `_IncludedRouter`
        # entries lack: every limited route answered 500 (s2-06, fixed 2026-12-09 in s2-06a).
        route = request.scope.get("route")
        template = getattr(route, "path", request.scope["path"])
        key = (f"{FastAPILimiter.prefix}:route:{rate_limit_subject(client_ip(request))}:{request.method}:{template}:"
               f"{self.times}/{self.milliseconds}")
        pexpire = await _hit(key, self.times, self.milliseconds)
        if pexpire != 0:
            callback = self.callback or FastAPILimiter.http_callback
            return await callback(request, response, pexpire)


def route_limits(env_var: str, default: str, *, fail_open: bool = False) -> list:
    """Per-client route limiters from `env_var` ("times/seconds[,times/seconds]"), else
    `default`, as Depends() entries for a route's dependencies."""
    return [Depends(RouteRateLimiter(times=t, seconds=s, fail_open=fail_open))
            for t, s in _parse_limits(os.getenv(env_var) or default)]


def _parse_limits(spec: str) -> list[tuple[int, int]]:
    limits = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        times, seconds = part.split("/", 1)
        limits.append((int(times), int(seconds)))
    return limits


def user_rate_limit(name: str, env_var: str, default: str = "") -> Callable:
    """Per-user limiter dependency configured by `env_var` ("times/seconds[,times/seconds]"),
    else `default`; a no-op when both are empty. Used on job and slice submission only, so
    it fails open when the limiter store is unavailable (limiter_unavailable)."""
    from s0.models import User
    from security import get_current_user

    limits = _parse_limits(os.getenv(env_var, default))

    async def dependency(request: Request, response: Response,
                         current_user: User = Depends(get_current_user)) -> None:
        for times, seconds in limits:
            key = f"{FastAPILimiter.prefix}:user:{name}:{current_user.id}:{times}/{seconds * 1000}"
            try:
                pexpire = await _hit(key, times, seconds * 1000)
            except LIMITER_STORE_ERRORS:
                return limiter_unavailable(request, fail_open=True)
            if pexpire != 0:
                return await FastAPILimiter.http_callback(request, response, pexpire)

    dependency.limits = limits  # type: ignore[attr-defined]
    return dependency


async def http_callback(request: Request, response: Response, pexpire: int) -> None:
    """429 in the API's error envelope (rate_limited); FastAPILimiter.init(http_callback=...)."""
    retry_after = max(-(-int(pexpire) // 1000), 1)
    from services.security_events import net, security_event
    route = getattr(request.scope.get("route"), "path", request.scope.get("path"))
    security_event("rate_limited", method=request.method, route=route, net=net(client_ip(request)),
                   retry_after=retry_after)
    raise ApiError(429, "rate_limited", "Too Many Requests", retry_after=retry_after)
