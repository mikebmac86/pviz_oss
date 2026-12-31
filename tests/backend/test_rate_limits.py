# SPDX-License-Identifier: AGPL-3.0-only
"""Rate limits (fastapi-limiter 0.1.6 with services/rate_limit.py identity and keys).

P2a (AP-A02-04) defaults: PVIZ_RATE_LIMIT_CLIENT_IP=xff-last, PVIZ_RATE_LIMIT_ROUTE_KEYS=1, and
X-Forwarded-For is believed only when the TCP peer is a trusted proxy (PVIZ_TRUSTED_PROXY_CIDRS,
default loopback + private ranges). The TestClient's peer is "testclient" (not an address, never
trusted), so plain `client` requests are identified as "testclient" whatever headers they send;
`via_proxy(...)` models requests arriving from a trusted proxy address. Per-user job creation limit
20/h is unchanged.
"""
from __future__ import annotations

import pytest
from starlette.requests import Request

from helpers import api_login, api_signup, make_job, unique_email

pytestmark = pytest.mark.current


def _req(headers: dict, client_host="203.0.113.9"):
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/x", "headers": raw, "client": (client_host, 1234)})


def via(peer: str, xff: str | None = None) -> dict:
    """Headers for a request arriving from TCP peer `peer` (see conftest.with_test_peer)."""
    h = {"X-Test-Peer": peer}
    if xff is not None:
        h["X-Forwarded-For"] = xff
    return h


def test_rate_limit_config_defaults():
    import ipaddress
    from services import rate_limit
    assert rate_limit.CLIENT_IP_SOURCE == "xff-last"
    assert rate_limit.ROUTE_KEYS is True
    assert set(rate_limit.TRUSTED_PROXIES) == {ipaddress.ip_network(n) for n in (
        "127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")}


@pytest.mark.parametrize("peer,headers,expected", [
    ("203.0.113.9", {}, "203.0.113.9"),
    # untrusted peer (a client reaching the API directly): forwarding headers ignored
    ("203.0.113.9", {"X-Forwarded-For": "198.51.100.1"}, "203.0.113.9"),
    ("203.0.113.9", {"X-Forwarded-For": "198.51.100.1, 10.0.0.2"}, "203.0.113.9"),
    ("testclient", {"X-Forwarded-For": "198.51.100.1"}, "testclient"),
    # trusted proxy peer: the LAST entry (the address the proxy set or appended)
    ("172.18.0.5", {"X-Forwarded-For": "198.51.100.1"}, "198.51.100.1"),
    ("172.18.0.5", {"X-Forwarded-For": "6.6.6.6, 198.51.100.1"}, "198.51.100.1"),
    ("10.0.0.2", {"X-Forwarded-For": " , 198.51.100.2 "}, "198.51.100.2"),
    ("::ffff:10.0.0.2", {"X-Forwarded-For": "2001:db8::1"}, "2001:db8::1"),
    # trusted peer, but the entry is not an address: fall back to the peer
    ("172.18.0.5", {"X-Forwarded-For": "unknown"}, "172.18.0.5"),
    ("172.18.0.5", {"X-Forwarded-For": "198.51.100.1:443"}, "172.18.0.5"),
    ("172.18.0.5", {"X-Forwarded-For": " , "}, "172.18.0.5"),
])
def test_client_ip_trusts_forwarding_only_from_trusted_proxies(peer, headers, expected):
    from services.rate_limit import client_ip
    assert client_ip(_req(headers, client_host=peer)) == expected


def test_trusted_proxy_cidrs_parsing(monkeypatch):
    from services import rate_limit
    assert rate_limit._parse_networks("") == ()
    assert [str(n) for n in rate_limit._parse_networks(" 172.31.250.10/32 ,fd00::/8")] == ["172.31.250.10/32",
                                                                                         "fd00::/8"]
    with pytest.raises(RuntimeError, match="not a network"):
        rate_limit._parse_networks("caddy")
    monkeypatch.setattr(rate_limit, "TRUSTED_PROXIES", rate_limit._parse_networks("172.31.250.10/32"))
    assert rate_limit.client_ip(_req({"X-Forwarded-For": "198.51.100.1"}, "172.31.250.11")) == "172.31.250.11"
    assert rate_limit.client_ip(_req({"X-Forwarded-For": "198.51.100.1"}, "172.31.250.10")) == "198.51.100.1"


def test_signup_limit_3_per_hour_per_ip(client):
    for _ in range(3):
        assert api_signup(client, unique_email("rl")).status_code == 202
    r = api_signup(client, unique_email("rl"))
    assert r.status_code == 429
    body = r.json()
    assert (body["detail"], body["error"], r.headers["X-PViz-Error"]) == ("Too Many Requests", "rate_limited", "rate_limited")
    assert 3500 <= int(r.headers["Retry-After"]) <= 3600 and body["retry_after"] == int(r.headers["Retry-After"])


def test_signup_limit_counts_rejected_requests(client):
    """Limiter dependencies run before body validation: 422s consume the budget."""
    for _ in range(3):
        assert client.post("/auth/signup", json={"email": "bad"}).status_code == 422
    assert api_signup(client, unique_email("rl")).status_code == 429


def test_spoofed_xff_does_not_change_identity_of_direct_client(client):
    for i in range(3):
        api_signup(client, unique_email("rl"), headers={"X-Forwarded-For": f"198.51.100.{i}"})
    assert api_signup(client, unique_email("rl"), headers={"X-Forwarded-For": "198.51.100.77"}).status_code == 429


def test_clients_behind_trusted_proxy_are_distinguished(client):
    for _ in range(3):
        assert api_signup(client, unique_email("rl"), headers=via("172.18.0.5", "198.51.100.7")).status_code == 202
    assert api_signup(client, unique_email("rl"), headers=via("172.18.0.5", "198.51.100.7")).status_code == 429
    # Another real client (the proxy set a different address) has its own budget.
    assert api_signup(client, unique_email("rl"), headers=via("172.18.0.5", "198.51.100.8")).status_code == 202


def test_client_prefix_behind_appending_proxy_is_ignored(client):
    """A proxy that APPENDS: the client-chosen first entry rotates, the last (real) one does not."""
    codes = [api_signup(client, unique_email("rl"), headers=via("172.18.0.5", f"203.0.113.{i}, 198.51.100.9"))
             .status_code for i in range(4)]
    assert codes == [202, 202, 202, 429]


def test_direct_untrusted_peer_cannot_bypass_with_forwarding_headers(client):
    """A client that reaches the API directly (public address, not a trusted proxy) is its own identity."""
    codes = [api_signup(client, unique_email("rl"), headers=via("203.0.113.50", f"198.51.100.{i}")).status_code
             for i in range(4)]
    assert codes == [202, 202, 202, 429]


def test_login_limit_10_per_5_minutes(client):
    email = unique_email("rl-login")
    for _ in range(10):
        assert api_login(client, email, "wrong-password-1").status_code == 401
    r = api_login(client, email, "wrong-password-1")
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= 300
    # Separate counter per path: /auth/token is still open.
    assert client.post("/auth/token", data={"username": email, "password": "x" * 8}).status_code == 401


def test_route_keys_off_still_limits_and_never_500s(client, monkeypatch):
    """PVIZ_RATE_LIMIT_ROUTE_KEYS=0 (production until s2-06a): fastapi-limiter's own __call__
    crashed on FastAPI's `_IncludedRouter` routes, so every limited route answered 500. The
    setting is now ignored: the declared 10 / 5 min login limit holds either way."""
    from services import rate_limit
    monkeypatch.setattr(rate_limit, "ROUTE_KEYS", False)
    email = unique_email("rl-off")
    for _ in range(10):
        assert api_login(client, email, "wrong-password-1").status_code == 401
    assert api_login(client, email, "wrong-password-1").status_code == 429


def test_limiter_keys_are_per_ip_method_route_template_and_limit(client, redis_conn):
    api_signup(client, unique_email("rl"), headers=via("172.18.0.5", "198.51.100.20"))
    keys = sorted(k.decode() for k in redis_conn.keys("fastapi-limiter:*"))
    assert keys == ["fastapi-limiter:route:198.51.100.20:POST:/auth/signup:10/86400000",
                    "fastapi-limiter:route:198.51.100.20:POST:/auth/signup:3/3600000"]


def test_artifact_links_limiters_are_independent_per_route(client, db, redis_conn, verified_user):
    """P1-F04 fixed by ROUTE_KEYS=1: the 10/min and 200/day limiters each have their own counter,
    keyed by route template (not per job id)."""
    job = make_job(db, verified_user.id, status="running")
    url = f"/jobs/{job.id}/artifact-links"
    codes = [client.get(url, headers=verified_user.headers).status_code for _ in range(11)]
    assert codes == [409] * 10 + [429]                    # 409 job_not_completed until the limit
    other = make_job(db, verified_user.id, status="running")
    assert client.get(f"/jobs/{other.id}/artifact-links", headers=verified_user.headers).status_code == 429
    keys = sorted(k.decode() for k in redis_conn.keys("fastapi-limiter:route:*artifact-links*"))
    assert keys == ["fastapi-limiter:route:testclient:GET:/jobs/{job_id}/artifact-links:10/60000",
                    "fastapi-limiter:route:testclient:GET:/jobs/{job_id}/artifact-links:200/86400000"]


def test_job_submission_per_user_limit(client, redis_conn, verified_user, other_user):
    """Short-window per-user throttle in Valkey (PVIZ_JOB_RATE_LIMIT, default 10/3600), keyed by
    user id — not by client IP — in front of the database quotas."""
    import api.jobs
    from helpers import job_payload
    limits = api.jobs.job_submission_rate_limit.limits
    assert limits == [(1000, 3600)]                                  # the suite's envfile
    saved = list(limits)
    limits[:] = [(2, 3600)]
    try:
        for i in range(2):
            assert client.post("/jobs/github", json=job_payload(f"octo-org/r{i}"),
                               headers=verified_user.headers).status_code == 201
        r = client.post("/jobs/github", json=job_payload("octo-org/r3"), headers=verified_user.headers)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
        assert client.post("/jobs/github", json=job_payload("octo-org/r4"),
                           headers={**verified_user.headers, "X-Forwarded-For": "198.51.100.99"}).status_code == 429
        assert client.post("/jobs/github", json=job_payload("octo-org/r5"),
                           headers=other_user.headers).status_code == 201
        keys = sorted(k.decode() for k in redis_conn.keys(f"*user:jobs:{verified_user.id}*"))
        assert keys and all(":2/3600000" in k for k in keys)
    finally:
        limits[:] = saved


def test_job_submission_limit_not_consumed_by_unauthenticated(client, redis_conn):
    assert client.post("/jobs/github", json={"repo": "octo-org/x"}).status_code == 401
    assert redis_conn.keys("*user:jobs:*") == []



class _UnreachableStore:
    """Stands in for the limiter's Valkey connection during an outage."""
    async def evalsha(self, *a, **k):
        from redis.exceptions import ConnectionError
        raise ConnectionError("Error 111 connecting to valkey:6379. Connection refused.")

    script_load = evalsha


def test_limiter_store_outage_refuses_auth_with_503_not_500(client, monkeypatch, verified_user):
    """P4b: authentication routes fail closed with a stable code when the limiter store is down."""
    from fastapi_limiter import FastAPILimiter
    monkeypatch.setattr(FastAPILimiter, "redis", _UnreachableStore())
    r = api_login(client, verified_user.email, verified_user.password)
    assert r.status_code == 503 and r.json()["error"] == "rate_limit_unavailable"
    assert r.headers["Retry-After"] == "30"


def test_limiter_store_outage_lets_submission_through_to_admission(client, monkeypatch, verified_user):
    """P4b: job submission fails open on a limiter outage; PostgreSQL quotas and admission decide."""
    from fastapi_limiter import FastAPILimiter
    from helpers import job_payload
    monkeypatch.setattr(FastAPILimiter, "redis", _UnreachableStore())
    r = client.post("/jobs/github", json=job_payload(), headers=verified_user.headers)
    assert r.status_code == 201, r.text
