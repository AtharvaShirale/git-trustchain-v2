"""Opt-in browser test of the built site and genuine paired backend."""

import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest


@pytest.mark.skipif(os.getenv("TRUSTCHAIN_BROWSER_TEST") != "1", reason="Requires the built frontend and local browser")
def test_use_individual_payments_and_inspect_validator_responses():
    from playwright.sync_api import expect, sync_playwright

    root = Path(__file__).resolve().parents[1]
    assert (root / "frontend/dist/index.html").is_file()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "TRUSTCHAIN_SERVE_FRONTEND": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    backend = subprocess.Popen(
        [sys.executable, "-B", "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--ws-max-size", "1024", "--ws-max-queue", "4"],
        cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            assert backend.poll() is None
            try:
                with urlopen(f"{base}/api/health", timeout=3) as response:
                    assert response.status == 200
                    break
            except OSError:
                time.sleep(0.3)
        else:
            pytest.fail("Backend did not become ready")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base)
            page.get_by_role("button", name="Transactions", exact=True).click()
            expect(page.get_by_text("Backend Live", exact=True)).to_be_visible(timeout=15_000)
            page.get_by_role("button", name="Individual Mode", exact=True).click()
            expect(page.get_by_text("Enable Continuous Mode", exact=False)).to_be_visible()
            page.get_by_role("button", name="Send Payment").click()
            expect(page.get_by_role("heading", name="Traditional PoS · committed")).to_be_visible(timeout=20_000)
            expect(page.get_by_role("heading", name="TrustChain · committed")).to_be_visible(timeout=20_000)
            page.get_by_role("button", name="Inspect TrustChain validators for attempt 1").click()
            expect(page.get_by_text("1–50 of 1000")).to_be_visible()
            page.get_by_role("button", name="Next validators").click()
            expect(page.get_by_text("51–100 of 1000")).to_be_visible()
            page.get_by_role("button", name="050", exact=True).click()
            expect(page.get_by_role("heading", name="TrustChain · Validator 050")).to_be_visible()
            page.get_by_role("button", name="Continuous Mode", exact=True).click()
            expect(page.get_by_role("heading", name="TrustChain · committed")).to_be_visible()
            expect(page.get_by_role("button", name="Run until next trust update")).to_be_enabled()
            page.get_by_role("button", name="Run until next trust update").click()
            expect(page.locator('section[aria-label="Payment lab"]').get_by_text(re.compile(r"paused .*Trust version 1"))).to_be_visible(timeout=90_000)
            expect(page.get_by_role("columnheader", name="Previous → effective trust")).to_be_visible()
            page.get_by_role("button", name="Queue payment", exact=True).click()
            expect(page.get_by_role("heading", name=re.compile(r"Payment #40001"))).to_be_visible()
            page.get_by_role("button", name="Run until payment resolves", exact=True).click()
            expect(page.get_by_role("heading", name="Traditional PoS · committed")).to_be_visible(timeout=20_000)
            expect(page.get_by_role("heading", name="TrustChain · committed")).to_be_visible(timeout=20_000)
            other = browser.new_context()
            assert other.request.get(base + "/api/lab").status == 401
            assert other.request.post(base + "/api/research/claim").status == 503
            assert not errors, errors
            browser.close()
    finally:
        backend.terminate()
        backend.wait(timeout=15)
