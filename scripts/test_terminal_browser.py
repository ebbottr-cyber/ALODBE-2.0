"""Run Playwright smoke tests against a built app and an empty, temporary ledger."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8710"
ROUTES = (
    "home",
    "bist",
    "nasdaq",
    "nyse",
    "xetra",
    "binance_futures",
    "bealod_solana",
    "watchlists",
    "equity",
    "radar",
    "valuation",
    "news",
    "reports",
    "correlation",
    "models",
    "ai",
    "replay",
    "paper",
    "risk",
    "data",
    "system",
    "markets",
    "office",
)
WIDTHS = (360, 390, 430, 768, 1024, 1440, 1920)


def wait_for_backend(server, token):
    for _ in range(80):
        if server.poll() is not None:
            raise RuntimeError("Temporary backend could not start on its default port")
        try:
            # Verify the temporary instance's own token rather than an unrelated listener.
            from urllib.request import Request

            req = Request(
                BASE + "/api/auth/verify", headers={"Authorization": "Bearer " + token}
            )
            with urlopen(req, timeout=1) as response:
                if response.status == 204:
                    return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Temporary backend did not become ready")


def smoke(browser, token, output):
    screen_counts = {}
    latencies = []
    for width in WIDTHS:
        context = browser.new_context(
            viewport={"width": width, "height": 1000},
            is_mobile=width < 768,
            has_touch=width < 768,
        )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error, output=errors: output.append(str(error)))
        page.on(
            "console",
            lambda item, output=errors: (
                output.append(item.text) if item.type == "error" else None
            ),
        )
        page.goto(BASE)
        page.get_by_label("Erişim anahtarı").fill(token)
        page.get_by_role("button", name="Giriş yap").click()
        expect(page.get_by_role("heading", name="Portföy merkezi")).to_be_visible()
        start = time.perf_counter()
        response = context.request.get(BASE + "/api/health")
        assert response.ok
        latencies.append(round((time.perf_counter() - start) * 1000, 2))
        for route in ROUTES:
            if width <= 760:
                page.get_by_role("button", name="Menüyü aç veya kapat").click()
            tab = page.get_by_role("tab").nth(ROUTES.index(route))
            tab.click()
            expect(page).to_have_url(BASE + "/#/" + route)
            expect(page.locator("main > section").first).to_be_visible()
            assert page.evaluate(
                "document.documentElement.scrollWidth <= innerWidth + 1"
            ), (
                width,
                route,
                page.evaluate(
                    """Array.from(document.querySelectorAll('main *'))
                  .filter(el => el.getBoundingClientRect().right > innerWidth + 1)
                  .slice(0, 8).map(el => [el.tagName, el.className, el.getBoundingClientRect().width])"""
                ),
            )
            if route in (
                "bist",
                "nasdaq",
                "nyse",
                "xetra",
                "binance_futures",
                "bealod_solana",
            ):
                expect(page.get_by_role("heading", name="Auto Paper denetimi")).to_be_visible()
                expect(page.get_by_role("button", name="Başlat", exact=True)).to_be_disabled()
                expect(page.get_by_role("button", name="Durdur", exact=True)).to_be_disabled()
            if width in (390, 1440) and route in ("home", "bist"):
                if route == "bist":
                    expect(page.get_by_text("Gerçek emir", exact=True)).to_be_visible()
                page.screenshot(path=output / f"{route}-{width}.png")
        screen_counts[width] = len(ROUTES)
        if width == 390:
            page.keyboard.press("Control+k")
            expect(page.get_by_role("dialog")).to_be_visible()
            page.get_by_role("button", name="Sembol ara").click()
            expect(
                page.get_by_text("V131 sembol kataloğu bu piyasa için kullanılamıyor.")
            ).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog")).not_to_be_visible()
        assert not errors, (width, errors)
        context.close()

    context = browser.new_context()
    page = context.new_page()
    page.goto(BASE + "/#/nasdaq")
    page.get_by_label("Erişim anahtarı").fill(token)
    page.get_by_role("button", name="Giriş yap").click()
    expect(page.get_by_role("heading", name="NASDAQ", exact=True)).to_be_visible()
    page.wait_for_function("() => navigator.serviceWorker.controller !== null")
    cached = page.evaluate(
        """async () => {
          const keys = await caches.keys();
          const entries = await Promise.all(keys.map(async key => {
            return (await (await caches.open(key)).keys()).map(req => req.url);
          }));
          return entries.flat();
        }"""
    )
    assert cached and all("/api" not in path and token not in path for path in cached)
    assert any(path.endswith(".js") for path in cached)
    context.set_offline(True)
    assert page.evaluate("""async () => {
        try { await fetch("/api/dashboard"); return false; }
        catch { return true; }
    }""")
    page.reload()
    expect(page.get_by_role("button", name="Giriş yap")).to_be_visible()
    expect(page.get_by_text("OFFLINE · Bağlantı yok")).to_be_visible()
    context.close()
    return {
        "viewports": screen_counts,
        "api_health_roundtrip_ms": latencies,
        "offline_shell": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--python", default=ROOT / ".venv/bin/python", type=Path)
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if not (ROOT / "frontend/dist/index.html").is_file():
        parser.error("Build frontend before running the browser suite")
    with tempfile.TemporaryDirectory(prefix="alodbe-terminal-test-") as data_dir:
        token = secrets.token_urlsafe(32)
        # Do not inherit ALODBE runtime credentials or operator-approved providers.
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ALODBE_")
        }
        env.update(
            ALODBE_ACCESS_TOKEN=token,
            ALODBE_DATA_DIR=data_dir,
            ALODBE_AUTO_PAPER_AUTOSTART="false",
            ALODBE_LOG_LEVEL="warning",
        )
        with (args.output / "browser-backend.log").open("w") as log:
            server = subprocess.Popen(
                [str(args.python), "-m", "alodbe"],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=log,
            )
            try:
                wait_for_backend(server, token)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=args.chromium)
                    summary = smoke(browser, token, args.output)
                    summary["browser_version"] = browser.version
                    browser.close()
                status = Path(f"/proc/{server.pid}/status")
                if status.is_file():
                    for line in status.read_text().splitlines():
                        if line.startswith(("VmRSS:", "VmHWM:")):
                            field, value = line.split(":", 1)
                            summary[field + "_KiB"] = int(value.split()[0])
                report = json.dumps(summary, indent=2) + "\n"
                (args.output / "browser-results.json").write_text(report)
                print(report, end="")
            finally:
                server.terminate()
                server.wait(timeout=15)


if __name__ == "__main__":
    main()
