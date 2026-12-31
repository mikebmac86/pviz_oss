# SPDX-License-Identifier: AGPL-3.0-only
# main.py
from __future__ import annotations

import asyncio
import os

from fastapi import FastAPI, status, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from redis import asyncio as aioredis
from fastapi_limiter import FastAPILimiter

from db import require_schema
from api import admin as admin_api
from api import auth as auth_api
from api import contact as contact_router
from api import jobs as jobs_api
from api import slices as slice_api
from api import usage as usage_api
from services import challenge
from services import health as health_checks
from services.usage_policy import log_effective_config
from services import origin_check
from services import rate_limit
from services.redaction import describe
from services import api_errors
from s0.db import SchemaNotCurrent
import logging
from typing import Dict, Any

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

# Reuse the same env var convention as jobs_queue.py
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
HEALTH_PROBE_TIMEOUT_SECONDS = float(os.getenv("PVIZ_HEALTH_PROBE_TIMEOUT_SECONDS", "5"))

# P2a (AP-A02-11): /docs, /redoc and /openapi.json are off unless PVIZ_API_DOCS_ENABLED=1
# (development only; the edge blocks them as well). app.openapi() keeps working in-process
# for contract tests and tooling.
API_DOCS_ENABLED = os.getenv("PVIZ_API_DOCS_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")

app = FastAPI(
    title="PViz",
    version="2.0.0",                # API contract v2 (S2): validation/P4b/API_CONTRACT.md
    docs_url="/docs" if API_DOCS_ENABLED else None,
    redoc_url="/redoc" if API_DOCS_ENABLED else None,
    openapi_url="/openapi.json" if API_DOCS_ENABLED else None,
)

# ============================================================================
# CORS MIDDLEWARE
# ============================================================================

api_errors.install(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(origin_check.ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# ============================================================================
# ORIGIN / REFERER CHECK (P2a, AP-A02-10)
# ============================================================================

@app.middleware("http")
async def refuse_cross_site_state_changes(request: Request, call_next):
    """Refuse state-changing requests a browser sent from a foreign origin (services/origin_check.py)."""
    refusal = origin_check.refusal(request.method, request.url.path, request.headers)
    if refusal is not None:
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN,
                            content={"detail": refusal, "error": "cross_site_request"},
                            headers={"X-PViz-Error": "cross_site_request"})
    return await call_next(request)

# ============================================================================
# SECURITY HEADERS MIDDLEWARE
# ============================================================================

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """
    Add security headers to all responses.
    
    These headers protect against common web vulnerabilities:
    - X-Content-Type-Options: Prevents MIME type sniffing
    - X-Frame-Options: Prevents clickjacking
    - X-XSS-Protection: Enables browser XSS filter
    - Strict-Transport-Security: Enforces HTTPS
    """
    response = await call_next(request)
    
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    
    return response

# Global Redis client (initialized in startup)
redis_client = None


@app.on_event("startup")
async def on_startup() -> None:
    """
    Application startup hook.

    - Validate critical configuration (no payment, LLM or MCP settings exist).
    - Require the database schema at the code's migration head. The API never creates
      tables: the schema comes only from the migration step (python -m s0.migrate).
    - Initialize Redis-based rate limiting.
    """
    global redis_client

    log.info("Starting PViz backend...")
    if not os.getenv("JWT_SECRET_KEY"):
        raise RuntimeError("JWT_SECRET_KEY environment variable is required")
    if not os.getenv("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL environment variable is required")

    # Turnstile (PVIZ-RELAUNCH-009): an enforced challenge with a missing or unsafe
    # configuration stops the API instead of running without the challenge.
    try:
        challenge_cfg = challenge.validate_config()
    except challenge.ChallengeConfigError as e:
        log.error("✗ Turnstile configuration: %s", e)
        raise RuntimeError(f"Turnstile configuration: {e}") from None
    log_effective_config("api", turnstile={"environment": challenge_cfg.environment,
                                           "enforced": challenge_cfg.enforced,
                                           "hostnames": list(challenge_cfg.hostnames),
                                           "test_keys": challenge_cfg.uses_test_secret,
                                           "cloudflare_endpoint": challenge_cfg.verify_url == challenge.CLOUDFLARE_VERIFY_URL})

    try:
        revision = require_schema()
        log.info("✓ Database schema at %s", revision)
    except SchemaNotCurrent as e:
        log.error("✗ %s", e)
        raise RuntimeError(f"Database schema not ready: {e}") from None
    except Exception as e:
        log.error(f"✗ Database check failed: {describe(e)}")
        raise RuntimeError(f"Database check failed ({describe(e)})") from None

    # =========================================================================
    # REDIS INITIALIZATION & RATE LIMITING
    # =========================================================================
    try:
        # Bounded: an unreachable limiter store fails a check in seconds (rate_limit.py
        # turns that into fail-open or a 503), never hangs a request.
        redis_client = aioredis.from_url(
            REDIS_URL,
            socket_connect_timeout=2,
            socket_timeout=2,
            encoding="utf-8",
            decode_responses=True,
        )
        await redis_client.ping()
        log.info("✓ Redis connected")
        
        # Initialize rate limiter (client identity: services/rate_limit.py)
        await FastAPILimiter.init(redis_client, identifier=rate_limit.identifier,
                                  http_callback=rate_limit.http_callback)
        log.info("✓ Rate limiter initialized")
    except Exception as e:
        log.error(f"✗ Redis initialization failed: {describe(e)}")
        raise RuntimeError(f"Redis initialization failed ({describe(e)})") from None
    
    # =========================================================================
    # STARTUP COMPLETE
    # =========================================================================
    log.info("=" * 60)
    log.info("✓ PViz backend startup complete")
    log.info("=" * 60)


@app.on_event("shutdown")
async def on_shutdown() -> None:
    """
    Application shutdown hook.
    Clean up Redis connection.
    """
    global redis_client
    
    if redis_client:
        await redis_client.close()
        log.info("✓ Redis connection closed")


# ============================================================================
# HEALTH CHECK ENDPOINTS - For Docker health checks and monitoring
# ============================================================================
# /health, /health/live and /health/ready are internal: the production edge
# returns 404 for /health and /health/*. Deploy tooling calls them on the Docker
# network. Responses carry one status per dependency and never error text
# (SEC-12): see services/health.py.

def _health_response(checks: Dict[str, str], critical: tuple[str, ...]) -> JSONResponse:
    ok = all(checks[name] == health_checks.HEALTHY for name in critical)
    return JSONResponse(
        status_code=status.HTTP_200_OK if ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "healthy" if ok else "unhealthy",
            "service": "pviz-backend-api",
            "checks": {name: {"status": value} for name, value in checks.items()},
        },
    )


async def _probe(check, failed: str) -> str:
    """Run a blocking probe in the threadpool, bounded by HEALTH_PROBE_TIMEOUT_SECONDS."""
    try:
        return await asyncio.wait_for(run_in_threadpool(check), HEALTH_PROBE_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        log.warning("health: %s timed out", check.__name__)
        return failed


async def _redis_status() -> str:
    if redis_client is None:
        return health_checks.UNHEALTHY
    try:
        await asyncio.wait_for(redis_client.ping(), HEALTH_PROBE_TIMEOUT_SECONDS)
        return health_checks.HEALTHY
    except Exception as e:
        log.warning("health: redis check failed (%s)", describe(e))
        return health_checks.UNHEALTHY


@app.get("/health", status_code=200, tags=["health"])
async def health_check() -> JSONResponse:
    """
    Full dependency check: 200 when the database and Redis are reachable, else 503.
    Storage and the work directory are reported but not critical.
    """
    checks = {
        "database": await _probe(health_checks.check_database, health_checks.UNHEALTHY),
        "redis": await _redis_status(),
        "storage": await _probe(health_checks.check_storage, health_checks.WARNING),
        "filesystem": await _probe(health_checks.check_filesystem, health_checks.WARNING),
    }
    return _health_response(checks, critical=("database", "redis"))


@app.get("/health/live", status_code=200, tags=["health"])
async def health_live() -> Dict[str, str]:
    """Process liveness: no I/O."""
    return {"status": "alive", "service": "pviz-backend-api"}


@app.get("/health/ready", status_code=200, tags=["health"])
async def health_ready() -> JSONResponse:
    """Dependency readiness for deploy gates: database and Redis, 200 or 503."""
    checks = {
        "database": await _probe(health_checks.check_database, health_checks.UNHEALTHY),
        "redis": await _redis_status(),
    }
    return _health_response(checks, critical=("database", "redis"))


@app.get("/ready", status_code=200, tags=["health"])
async def readiness_check() -> Dict[str, str]:
    """
    Readiness probe - checks if app is ready to serve traffic.
    
    This is a lighter-weight check than /health.
    Used by load balancers and Kubernetes readiness probes.
    
    Returns:
        200 OK with status "ready"
    """
    return {
        "status": "ready",
        "service": "pviz-backend-api"
    }


@app.get("/live", status_code=200, tags=["health"])
async def liveness_check() -> Dict[str, str]:
    """
    Liveness probe - checks if the process is alive.
    
    This is the simplest check - just confirms the process is running
    and not deadlocked. Used by Kubernetes liveness probes.
    
    If this fails, the container should be restarted.
    
    Returns:
        200 OK with status "alive"
    """
    return {
        "status": "alive",
        "service": "pviz-backend-api"
    }


# ============================================================================
# ROOT ENDPOINT (Optional)
# ============================================================================

@app.get("/", tags=["root"])
async def root() -> Dict[str, str]:
    """
    API root endpoint.
    
    Provides basic information about the API and links to documentation.
    """
    return {
        "service": "PViz API",
        "version": "2.0.0",
        "status": "running",
        "docs": "/docs",
        "health": "/health",
        "redoc": "/redoc"
    }


# ============================================================================
# ROUTERS - Include all API route modules
# ============================================================================

app.include_router(auth_api.router)
app.include_router(jobs_api.router)
app.include_router(slice_api.router)
app.include_router(usage_api.router)
app.include_router(admin_api.router)
app.include_router(contact_router.router)
