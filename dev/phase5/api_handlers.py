#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase5/api_handlers.py - observable behaviour of selected API handlers.

Runs INSIDE the backend image on the pviz-local internal network (real
Postgres/Valkey; Stripe and SMTP are the stack's dummies). For every route whose
handler name is listed below, calls it through the real FastAPI app (TestClient)
as an ordinary user, as an admin-less user and without auth, and records the
status code and the response's top-level JSON shape. Run it on two images and
compare the outputs to show a refactor kept behaviour.

Handlers: the 20 that changed from `async def` to `def` in Phase 5 closure.

Writes <out>/api-handlers.json (deterministic: ids and timestamps normalised).

usage: api_handlers.py --out DIR
"""
from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, "/app")

NAMES = {"list_active_products", "get_product", "admin_list_products", "admin_create_product", "admin_update_product",
         "create_checkout_session", "get_purchase_history", "list_users", "get_user", "update_user",
         "adjust_user_tokens", "admin_update_product_pricing", "logout", "get_token_balance", "get_token_overview",
         "list_token_transactions", "webhook_health", "contact"}


def shape(value, depth=0):
    """Type skeleton of a JSON value (keys and types, not values)."""
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in sorted(value.items())} if depth < 2 else "dict"
    if isinstance(value, list):
        return [shape(value[0], depth + 1)] if value else []
    return type(value).__name__


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)

    import main as app_main
    from fastapi.testclient import TestClient
    from api.auth import _build_jwt
    from bank_ops import _ensure_token_bank
    from db import SessionLocal
    from models import PlanEnum, User
    from security import hash_password

    db = SessionLocal()
    user = User(email=f"phase5h-{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password(uuid.uuid4().hex),
                plan=PlanEnum.FREE, is_active=True)
    user.is_verified = True
    db.add(user)
    db.flush()
    _ensure_token_bank(db, user.id)
    db.commit()
    db.refresh(user)
    hdr = {"Authorization": f"Bearer {_build_jwt(user)}"}
    db.close()

    routes = []
    for r in app_main.app.routes:
        ep = getattr(r, "endpoint", None)
        if ep is not None and ep.__name__ in NAMES:
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                routes.append((m, r.path, ep.__name__, inspect.iscoroutinefunction(ep)))

    bodies = {"contact": {"name": "Phase Five", "email": "phase5@example.com", "subject": "test",
                          "message": "Phase 5 closure handler check."},
              "create_checkout_session": {"product_id": str(uuid.uuid4())}}
    results = {}
    with TestClient(app_main.app, raise_server_exceptions=False) as client:
        for method, path, name, is_async in sorted(routes):
            url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
            row = {"handler": name, "async": is_async}
            for who, h in (("user", hdr), ("anonymous", {})):
                kw = {"headers": h}
                if method in ("POST", "PUT", "PATCH"):
                    kw["json"] = bodies.get(name, {})
                resp = client.request(method, url, **kw)
                try:
                    body = resp.json()
                except Exception:
                    body = None
                row[who] = {"status": resp.status_code, "shape": shape(body)}
            results[f"{method} {path}"] = row
            print(f"{method:6} {path:45} user={row['user']['status']} anon={row['anonymous']['status']}", flush=True)

    (out / "api-handlers.json").write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")
    print(f"API_HANDLERS=DONE ({len(results)} routes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
