# SPDX-License-Identifier: AGPL-3.0-only
"""e2e/flows/flows.py - end-to-end browser flows against a real PViz stack (e2e/flows/run.sh).

A real browser (Playwright, Chromium) drives the real frontend, which talks to the real API, database, Valkey and
object store. Nothing is mocked. Every flow starts from a new account, so the flows do not depend on each other's
data; they do run in order inside one stack.

Run inside the Playwright tool image (e2e/visual/Dockerfile.playwright), in the edge proxy's network namespace:
the frontend is http://localhost:3000, the API http://localhost:8000, and the API's file-mode emails are in
/emails.
"""
from __future__ import annotations

import re
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Callable, List, Tuple

from playwright.sync_api import Page, expect, sync_playwright

FRONT = "http://localhost:3000"
EMAILS = Path("/emails")
PASSWORD = "e2e-Correct-Horse-7"
TIMEOUT_MS = 20_000

FLOWS: List[Tuple[str, Callable[[Page], None]]] = []


def flow(fn: Callable[[Page], None]) -> Callable[[Page], None]:
    FLOWS.append((fn.__name__, fn))
    return fn


def new_email() -> str:
    return f"e2e-{uuid.uuid4().hex[:10]}@example.com"


def verification_link(email: str, timeout_s: float = 20.0) -> str:
    """The verification link of the email the API wrote for `email` (file mode)."""
    stem = email.replace("@", "_at_")
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for f in sorted(EMAILS.glob(f"*-{stem}.html")):
            text = f.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"https?://[^\s\"'<>]+/verify\?token=[A-Za-z0-9_\-.%]+", text)
            if m:
                return m.group(0)
        time.sleep(0.5)
    raise AssertionError(f"no verification email for {email} in {sorted(p.name for p in EMAILS.glob('*'))}")


def sign_up(page: Page, email: str) -> None:
    page.goto(f"{FRONT}/signup")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name=re.compile("Start analyzing for free")).click()
    expect(page).to_have_url(re.compile(r"/signup/verify-pending"), timeout=TIMEOUT_MS)


def verify(page: Page, email: str) -> None:
    link = verification_link(email)
    # the link names the public front URL of the deployment; the path and token are what matter here
    page.goto(f"{FRONT}{link[link.index('/verify'):]}")
    expect(page.get_by_text("Email verified!")).to_be_visible(timeout=TIMEOUT_MS)


def sign_in(page: Page, email: str, next_path: str = "") -> None:
    page.goto(f"{FRONT}/login" + (f"?next={next_path}" if next_path else ""))
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()


def verified_user(page: Page) -> str:
    email = new_email()
    sign_up(page, email)
    verify(page, email)
    return email


# --------------------------------------------------------------------------------------------------------- flows
@flow
def sign_up_verify_and_sign_in(page: Page) -> None:
    """A new account: sign up, follow the verification email, sign in, land on the dashboard."""
    email = verified_user(page)
    page.context.clear_cookies()
    sign_in(page, email)
    expect(page).to_have_url(re.compile(r"/dashboard"), timeout=TIMEOUT_MS)


@flow
def wrong_password_is_refused_and_stays_on_the_form(page: Page) -> None:
    email = verified_user(page)
    page.context.clear_cookies()
    page.goto(f"{FRONT}/login")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill("not-the-password-1")
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()
    expect(page.get_by_role("alert").or_(page.get_by_text(re.compile("Incorrect email or password", re.I)))).to_be_visible(
        timeout=TIMEOUT_MS)
    expect(page).to_have_url(re.compile(r"/login"))


@flow
def a_protected_page_sends_an_anonymous_visitor_to_sign_in_and_back(page: Page) -> None:
    email = verified_user(page)
    page.context.clear_cookies()
    page.goto(f"{FRONT}/jobs/new")
    expect(page).to_have_url(re.compile(r"/login\?next="), timeout=TIMEOUT_MS)
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name=re.compile(r"^Sign in$")).click()
    expect(page).to_have_url(re.compile(r"/jobs/new"), timeout=TIMEOUT_MS)


@flow
def an_analysis_request_is_validated_then_queued(page: Page) -> None:
    """The new-analysis form refuses an address that is not a GitHub repository, accepts one that is, and the
    job page shows the queued analysis (no worker runs in this stack)."""
    email = verified_user(page)
    page.context.clear_cookies()
    sign_in(page, email, "/jobs/new")
    expect(page).to_have_url(re.compile(r"/jobs/new"), timeout=TIMEOUT_MS)
    repo = page.locator("#repo")  # the repository field (a checkbox's label also says "repository")
    repo.fill("https://gitlab.com/someone/something")
    page.get_by_role("button", name=re.compile("Start analysis")).click()
    expect(page.get_by_text(re.compile("not supported|GitHub", re.I)).first).to_be_visible(timeout=TIMEOUT_MS)
    expect(page).to_have_url(re.compile(r"/jobs/new"))

    repo.fill("pallets/click")
    page.get_by_role("button", name=re.compile("Start analysis")).click()
    expect(page).to_have_url(re.compile(r"/jobs/[0-9a-f-]{8,}"), timeout=TIMEOUT_MS)
    expect(page.get_by_text(re.compile("click", re.I)).first).to_be_visible(timeout=TIMEOUT_MS)
    expect(page.get_by_text(re.compile("queued|waiting", re.I)).first).to_be_visible(timeout=TIMEOUT_MS)

    # the analysis is listed with the account's jobs
    page.goto(f"{FRONT}/jobs")
    expect(page.get_by_text(re.compile("pallets/click|click", re.I)).first).to_be_visible(timeout=TIMEOUT_MS)


@flow
def sign_out_ends_the_session(page: Page) -> None:
    email = verified_user(page)
    page.context.clear_cookies()
    sign_in(page, email)
    expect(page).to_have_url(re.compile(r"/dashboard"), timeout=TIMEOUT_MS)
    page.get_by_role("button", name=re.compile(re.escape(email.split("@")[0]) + "|account|menu", re.I)).first.click()
    page.get_by_role("menuitem", name="Sign out").click()
    page.goto(f"{FRONT}/dashboard")
    expect(page).to_have_url(re.compile(r"/login"), timeout=TIMEOUT_MS)


@flow
def the_demos_render_without_an_account(page: Page) -> None:
    page.context.clear_cookies()
    page.goto(f"{FRONT}/demos")
    expect(page.get_by_role("heading").first).to_be_visible(timeout=TIMEOUT_MS)
    expect(page.get_by_text(re.compile("Flask", re.I)).first).to_be_visible(timeout=TIMEOUT_MS)


# --------------------------------------------------------------------------------------------------------- runner
def main(argv: List[str]) -> int:
    only = set(argv[1:])
    unknown = only - {name for name, _ in FLOWS}
    if unknown:
        print(f"unknown flow(s): {sorted(unknown)}; known: {[name for name, _ in FLOWS]}")
        return 2
    out = Path("/out")
    failed: List[str] = []
    ran = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, fn in FLOWS:
            if only and name not in only:
                continue
            ran += 1
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            page = context.new_page()
            page.set_default_timeout(TIMEOUT_MS)
            started = time.monotonic()
            try:
                fn(page)
                print(f"PASS {name} ({time.monotonic() - started:.1f}s)", flush=True)
            except Exception:
                failed.append(name)
                print(f"FAIL {name}\n{traceback.format_exc()}", flush=True)
                if out.is_dir():
                    page.screenshot(path=str(out / f"{name}.png"), full_page=True)
            finally:
                context.close()
        browser.close()
    print(f"E2E_FLOWS {ran - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
