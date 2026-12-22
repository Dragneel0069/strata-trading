"""Chromium acceptance test on a local Strata instance. No trading services required."""

import json
import os
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

base = "http://127.0.0.1:3845"
out = Path(sys.argv[1] if len(sys.argv) > 1 else "browser-evidence")
out.mkdir(parents=True, exist_ok=True)
errors = []


def check(page):
    page.goto(base + "/quant")
    page.locator('a[href="/alpha"]').click()
    expect(page.locator("#run")).to_be_enabled(timeout=15000)
    page.click("#guide")
    page.locator("dialog button").click()
    page.screenshot(path=out / "alpha-plan.png", full_page=True)
    page.locator("#families input").last.uncheck()
    expect(page.locator("#seedCount")).to_have_text("10 starting sets")
    page.click("#reset")
    expect(page.locator("#seedCount")).to_have_text("14 starting sets")
    page.click("#run")
    expect(page.locator("#headline")).to_contain_text("Locked finalist", timeout=30000)
    page.screenshot(path=out / "alpha-validation.png", full_page=True)
    expect(page.locator("#view")).to_contain_text("Validation checks")
    print("PASS plan, settings, NIFTY discovery and validation")
    for selector in ("#export", "#csv"):
        with page.expect_download() as downloaded:
            page.click(selector)
        path = downloaded.value.path()
        if selector == "#export":
            report = json.loads(path.read_text())
            assert len(report["rounds"]) == 3 and not report["overlap"]
            assert len(report["gates"]) == 7
            assert report["test"]["days"][0] > report["training"]["end"]
        else:
            assert len(path.read_text().splitlines()) == len(report["trials"]) + 1
    for tab, label in (
        ("trials", "Development ranking"),
        ("decay", "ICIR"),
        ("trades", "Holdout fills"),
        ("paper", "Paper monitor"),
    ):
        page.click(f'[data-tab="{tab}"]')
        expect(page.locator("#view")).to_contain_text(label)
        if tab == "trades":
            for button in ("#fillCsv", "#gapCsv"):
                with page.expect_download():
                    page.click(button)
        page.screenshot(path=out / f"alpha-{tab}.png", full_page=True)
    page.fill("#paperNet", "-16000")
    page.click("#paperForm button")
    expect(page.locator("#view")).to_contain_text("Drawdown limit reached")
    page.fill("#paperNet", "500")
    page.click("#paperForm button")
    expect(page.locator("#paperMessage")).to_contain_text("already exists")
    page.locator("[data-edit]").first.click()
    page.fill("#paperNet", "-17000")
    page.click("#paperForm button")
    expect(page.locator("#view")).to_contain_text("17,000.00")
    page.screenshot(path=out / "alpha-paper.png", full_page=True)
    with page.expect_download():
        page.click("#paperCsv")
    print("PASS tabs, exports, journal drawdown and duplicate rejection")
    page.reload()
    page.select_option("#history", index=1)
    page.click('[data-tab="paper"]')
    expect(page.locator("#view")).to_contain_text("Drawdown limit reached")
    page.click("#run")
    expect(page.locator("#headline")).to_contain_text("Exploratory", timeout=20000)
    page.select_option("#market", "EURUSD")
    page.select_option("#rounds", "2")
    page.fill("#end", "2026-09-30")
    page.locator("summary").first.click()
    page.fill("#stop_pct", "0.3")
    page.check("#explore_exits")
    page.fill("#target_pct", "0.8")
    page.locator("summary").last.click()
    page.fill("#min_trades", "20")
    page.click("#run")
    expect(page.locator("#headline")).to_contain_text("EURUSD", timeout=15000)
    page.click('[data-tab="paper"]')
    page.click("#forward")
    expect(page.locator("#view")).to_contain_text("original decision is unchanged")
    page.screenshot(path=out / "alpha-forward.png", full_page=True)
    page.click('[data-tab="review"]')
    for width in [1024, 768, 390, 320]:
        page.set_viewport_size({"width": width, "height": 850})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if width == 390:
            page.screenshot(path=out / "alpha-mobile.png", full_page=True)
    page.set_viewport_size({"width": 1440, "height": 960})
    page.click("#lab")
    expect(page).to_have_url(base + "/quant?winner=1")
    expect(page.locator("#market")).to_have_value("EURUSD")
    assert not errors, errors
    print("PASS saved reports, overlap warning, FX risk settings, mobile widths and Quant Lab")


with sync_playwright() as pw:
    exe = os.getenv("CHROMIUM") or (
        "/usr/bin/chromium" if Path("/usr/bin/chromium").exists() else None
    )
    browser = pw.chromium.launch(executable_path=exe)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(8000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        check(page)
    except Exception:
        print(errors, page.inner_text("body")[:900])
        page.screenshot(path=out / "alpha-failure.png", full_page=True)
        raise
    finally:
        browser.close()
