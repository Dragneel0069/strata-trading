"""Exercise Strata/Wickline in Chromium against python -m qa.live_fixture."""

import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

root = "http://127.0.0.1:3845"
out = Path(sys.argv[1] if len(sys.argv) > 1 else "browser-evidence")
out.mkdir(parents=True, exist_ok=True)
errors = []


def observe(page):
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if "Content Security Policy" in msg.text else None)
    page.on("response", lambda res: errors.append(res.url) if res.url.startswith(root) and res.status >= 400 else None)


def check(context):
    back = context.new_page()
    back.goto(root + "/backtest")
    with context.expect_page() as opened:
        back.click("#wicklineRun")
    chart = opened.value
    status = chart.locator("#status-text")
    summary = chart.locator("#strata-context")
    expect(status).to_have_text("Backtest", timeout=20000)
    expect(summary).to_contain_text("75 bars · 8 simulated fills")
    symbol = parse_qs(urlsplit(chart.url).fragment)["s"][0]
    assert symbol.startswith("STRATA:NIFTY@")
    key = symbol.split("@")[1]
    run = context.request.get(root + f"/api/run/{key}/wickline", headers={
        "X-Workspace": back.evaluate("localStorage.strataId")
    }).json()
    chart.click('[data-tf="15m"]')
    expect(chart.locator("#toast")).to_contain_text("5m bars")
    expect(status).to_have_text("Backtest")
    print("PASS saved options run and interval lock")

    # Inspect the actual Lightweight Charts marker series during replay.
    chart.evaluate("""async () => {
      const {ChartView} = await import('./js/chart-view.js');
      const original = ChartView.prototype.applyPaperMarkers;
      ChartView.prototype.applyPaperMarkers = function() {
        original.call(this);
        document.body.dataset.fills = this.paperMarkers?.markers().length || 0;
      };
    }""")
    first = run["fills"][0]
    start = datetime.fromisoformat(first["t"]) - timedelta(minutes=5)
    chart.click("#rp-btn")
    chart.fill(".rp-date", start.isoformat(timespec="minutes"))
    chart.click("[data-rp=date]")
    chart.wait_for_selector("[data-rp=step]")
    expect(chart.locator("body")).to_have_attribute("data-fills", "0")
    chart.click("[data-rp=step]")
    expect(chart.locator("body")).to_have_attribute("data-fills", "1")
    expect(chart.locator(".lg-strata-fill")).to_contain_text(first["right"])
    chart.screenshot(path=out / "replay.png")
    chart.click("[data-rp=exit]")
    expect(chart.locator("body")).to_have_attribute("data-fills", "8")
    expect(status).to_have_text("Backtest")
    chart.wait_for_selector("#toast", state="hidden")
    chart.screenshot(path=out / "options.png")
    print("PASS replay hides future fills, reveals the next fill and restores all fills on exit")

    chart.click("#ind-btn")
    chart.fill("#ind-search", "MACD")
    chart.click('#ind-list [data-type="macd"]')
    chart.keyboard.press("Escape")
    expect(chart.locator(".pane-legends")).to_contain_text("MACD")
    chart.click("#ed-btn")
    with chart.expect_event("worker"):
        chart.click("#ed-add")
    expect(chart.locator(".lg-ind")).to_contain_text("EMA Cross Signals")
    print("PASS local script worker and EMA cross template")
    chart.click("#ed-close")
    chart.click("#strata-backtest")
    expect(chart).to_have_url(root + "/backtest?run=" + key)
    expect(chart.locator("#wicklineRun")).to_have_attribute("href", re.compile(key))
    print("PASS indicator and return to same run")

    back.goto(root + "/live")
    back.locator(".sym-btn", has_text="BTC/USDT").click()
    back.locator("#tfGroup button", has_text="1M").click()
    with context.expect_page() as opened:
        back.click("#wicklineLive")
    chart = opened.value
    expect(chart.locator("#status-text")).to_have_text("Last session", timeout=20000)
    expect(chart.locator("#symbol-ticker")).to_have_text("BTCUSDT")
    expect(chart.locator(".lg-meta")).to_contain_text("1m")
    chart.click("#strata-live")
    expect(chart.locator(".sym-btn.active")).to_have_text("BTC/USDT")
    expect(chart.locator("#tfGroup .active")).to_have_text("1M")
    chart.go_back()
    picker = chart.locator("#strata-market")
    expect(picker).to_have_value("STRATA:BTCUSDT", timeout=20000)
    chart.select_option("#mk-group", "strata")
    nifty = chart.locator('#mk-rows [data-sym="STRATA:NIFTY"]')
    expect(nifty.locator(".wl-price")).to_have_text(re.compile(r"\d+\.\d+"))
    nifty.click()
    expect(picker).to_have_value("STRATA:NIFTY")
    expect(chart.locator(".lg-meta")).to_contain_text("5m")
    chart.click('[data-tf="1m"]')
    expect(chart.locator("#toast")).to_contain_text("multiple of 5")
    markets = picker.locator("option").evaluate_all("rows => rows.map(o => o.value).filter(Boolean)")
    assert len(markets) == 11
    for market in markets:
        picker.select_option(market)
        expect(chart.locator(".lg-title .lg-name")).to_contain_text(market.split(":")[1])
        expect(chart.locator("#strata-context")).to_contain_text("15s refresh")
        expect(chart.locator("#status-text")).to_have_text("Last session")
    chart.click("#symbol-btn")
    chart.fill("#search-input", "NIFTY")
    chart.locator('.sr-row:has([data-src="strata"])').filter(has_text="NIFTY 50").first.click()
    expect(picker).to_have_value("STRATA:NIFTY")
    expect(chart.locator(".lg-meta")).to_contain_text("5m")
    chart.wait_for_selector("#toast", state="hidden")
    chart.screenshot(path=out / "markets.png")
    for width in (390, 320):
        chart.set_viewport_size({"width": width, "height": 820})
        assert chart.locator(".strata-bar").evaluate("e => e.scrollWidth <= e.clientWidth")
    chart.screenshot(path=out / "mobile.png")
    assert not errors, errors
    print("PASS Live Charts round trip, all 11 markets, search and narrow navigation")


with sync_playwright() as pw:
    executable = os.getenv("CHROMIUM") or ("/usr/bin/chromium" if Path("/usr/bin/chromium").exists() else None)
    browser = pw.chromium.launch(executable_path=executable)
    context = browser.new_context(viewport={"width": 1440, "height": 950})
    context.set_default_timeout(10000)
    context.on("page", observe)
    context.route(re.compile("^https?://(?!127[.]0[.]0[.]1:3845/)"), lambda route: route.abort())
    context.route_web_socket("**/*", lambda socket: None)
    try:
        check(context)
    except Exception:
        print(errors)
        context.pages[-1].screenshot(path=out / "failure.png")
        raise
    finally:
        browser.close()
