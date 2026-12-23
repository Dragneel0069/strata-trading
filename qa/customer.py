"""Browser acceptance tests. Run against a disposable local Strata instance only."""

import argparse
import csv
import json
import os
import re
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument("groups", nargs="*")
parser.add_argument("--root", default="http://127.0.0.1:3784")
parser.add_argument("--out", type=Path, default=Path("browser-evidence"))
parser.add_argument("--record", action="store_true")
args = parser.parse_args()
base = args.root.rstrip("/")
assert re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d+", base)
out = args.out
out.mkdir(exist_ok=True, parents=True)
suite = {}


def test(f):
    suite[f.__name__] = f
    return f


def log(kind, label, value=""):
    s = " ".join(str(value).split())
    writer.writerow([kind, label, s])
    stream.flush()
    if kind != "rank":
        print(kind, label, s[:180], flush=True)


def goto(path, ready):
    response = p.goto(base + path)
    assert response.ok
    q(ready).first.wait_for(timeout=70000)
    log("open", path, p.title())


def click(sel, i=0):
    loc = q(sel).nth(i)
    label = loc.evaluate("e=>e.getAttribute('aria-label')||e.innerText||e.title||e.id")
    loc.click()
    log("click", sel, label)


def check(sel, part=None):
    if part is not None:
        expect(q(sel).first).to_contain_text(part, timeout=18000)
    text = q(sel).first.inner_text()
    log("result", sel, text)
    assert not re.search(
        r"\b(undefined|NaN|Infinity)\b",
        text.replace("With no losing trades the ratio is undefined.", ""),
    ), text
    return text


def snap(name, full=False):
    p.wait_for_timeout(130)
    p.screenshot(path=out / (name + ".jpg"), full_page=full, type="jpeg", quality=88)
    log("capture", name + ".jpg")


def select(sel, value):
    q(sel).select_option(value)
    log("select", sel, value)
    assert q(sel).input_value() == value


def fill(sel, value):
    q(sel).fill(value)
    log("input", sel, value)


def dl(sel, i=0):
    with p.expect_download(timeout=35000) as d:
        click(sel, i)
    item = d.value
    path = item.path()
    name = item.suggested_filename
    assert path.stat().st_size > 0
    if name.lower().endswith("zip"):
        with ZipFile(path) as z:
            assert z.testzip() is None
            log("download", name, f"{len(z.namelist())} files, {path.stat().st_size} bytes")
            return z.namelist()
    if name.lower().endswith("json"):
        data = json.loads(path.read_text())
        assert data["paper_only"] is True
        log("download", name, data)
        item.save_as(out / name)
        return data
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert len(rows) > 1 and all(len(r) == len(rows[0]) for r in rows[1:]), name
    if name.startswith("signals-") and name.endswith(".csv"):
        item.save_as(out / (rows[1][1] + "-" + str(len(rows) - 1) + "-" + Path(name).name))
    if name.startswith(("drill-", "research-", "strata-tape.", "nifty-greeks-")) and name.endswith(".csv"):
        item.save_as(out / Path(name).name)
    log("download", name, f"{len(rows) - 1} rows {len(rows[0])} columns")
    return rows


def widths():
    for width in [1366, 1024, 850, 768, 390, 320]:
        p.set_viewport_size(dict(width=width, height=900))
        p.wait_for_timeout(120)
        w = p.evaluate("document.documentElement.scrollWidth")
        log("viewport", width, w)
        assert w <= width, (width, w)
    p.set_viewport_size(dict(width=1366, height=950))


def run(sel, url):
    with p.expect_response(
        lambda r: r.url.endswith(url) and r.request.method == "POST", timeout=45000
    ) as r:
        click(sel)
    data = r.value.json()
    log("response", url, r.value.status)
    assert r.value.ok, data
    expect(q(sel)).to_be_enabled(timeout=30000)
    return data


@test
def rankings():
    goto("/static/intraday/xauusd.html", "#rows tr")
    seen = set()
    while True:
        rows = q("#rows tr")
        for i in range(rows.count()):
            row = rows.nth(i)
            cells, uid, x, y = row.evaluate("""row=>{
                const b=row.querySelector("button");
                b.scrollIntoView({block:"center",inline:"center",behavior:"instant"});
                const r=b.getBoundingClientRect();
                const x=r.x+r.width/2,y=r.y+r.height/2;
                if(!b.contains(document.elementFromPoint(x,y)))throw Error("Button obscured");
                return [Array.from(row.cells,c=>c.innerText),row.dataset.i,x,y];
            }""")
            rank = int(cells[0].replace(",", ""))
            key = int(uid)
            assert key not in seen
            assert 1 <= rank <= len(seen) + 1
            p.mouse.click(x, y)
            result = p.evaluate(
                """()=>[document.querySelector('#name').innerText, document.querySelector('#spec').innerText, document.querySelector('#metrics b').innerText]"""
            )
            log("rank", str(key) + "/" + str(rank), " | ".join(result))
            assert (
                result[0] == cells[1]
                and result[1].startswith("Year rank " + str(rank) + " ")
                and result[2] == cells[-1]
            ), (cells, result)
            seen.add(key)
        if q("#next").is_disabled():
            break
        click("#next")
    assert seen == set(range(3820)), len(seen)
    snap("gold-last")
    log("verified", "Individual ranking buttons", len(seen))


@test
def gold():
    goto("/static/intraday/xauusd.html", "#rows tr")
    check("#metrics", "1,234.01")
    assert len(dl("#download")) == 3821
    assert len(dl("#log")) == 256
    dl("#pack")
    click("#next")
    click("#prev")
    fill("#find", "Keltner")
    select("#size", "1")
    click("#rows button")
    check("#name", "Keltner")
    click("#leader")
    select("#sort", "10")
    check("#netLabel", "Higher-cost")
    click("summary")
    check("details", "Exness")
    p.locator("#chart").hover()
    expect(q("#tip")).to_be_visible()
    snap("gold-study", True)
    widths()


@test
def guide():
    goto("/static/strategy-guide.html", ".filter")
    for i in [1, 2, 3, 4, 5, 6, 0]:
        click(".filter", i)
        assert q(".idea:visible").count() > 0
        check("#count")
    for i in range(q("details summary").count()):
        if q("details").nth(i).evaluate("e=>e.open"):
            click("details summary", i)
            assert not q("details").nth(i).evaluate("e=>e.open")
        click("details summary", i)
        assert q("details").nth(i).evaluate("e=>e.open")
    fill("#query", "zzzzmissing")
    expect(q("#save")).to_be_disabled()
    click("#reset")
    assert len(dl("#save")) == 21
    for v in q("#feed option").evaluate_all("els=>els.map(e=>e.value)"):
        select("#feed", v)
        check("#count")
    p.evaluate("scrollTo(0,0)")
    snap("research-guide")
    widths()


def main():
    global p, q, writer, stream
    failures = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM")
            or ("/usr/bin/chromium" if Path("/usr/bin/chromium").exists() else None)
        )
        for group in args.groups or [name for name in suite if name not in {"ledger", "heartbeat", "tape_fixture", "live"}]:
            with (out / (group + ".csv")).open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(["Action", "Control", "Observed output"])
                errors = []
                context = browser.new_context(
                    viewport={"width": 1366, "height": 950},
                    record_video_dir=out if args.record else None,
                    record_video_size={"width": 1366, "height": 950} if args.record else None,
                )
                p = context.new_page()
                p.set_default_timeout(40000)
                p.on("pageerror", lambda err: errors.append(str(err)))
                p.on("dialog", lambda dialog: dialog.accept())
                q = p.locator
                try:
                    suite[group]()
                    assert not errors, errors
                    log("PASS", group)
                except Exception as err:
                    traceback.print_exc()
                    failures.append(group)
                    log("FAIL", group, str(err) + " " + str(errors))
                    snap(group + "-error")
                finally:
                    video = p.video
                    context.close()
                    if video:
                        Path(video.path()).rename(out / (group + ".webm"))
        browser.close()
    if failures:
        sys.exit("Failed: " + str(failures))


@test
def study():
    goto("/static/intraday/report.html", "#grid tr")
    for sel in (
        '[data-mode="2"]',
        '[data-mode="3"]',
        '[data-mode="0"]',
        "[data-asset=EXTENDED]",
        "[data-asset=NZDUSD]",
        "[data-asset=NIFTY]",
    ):
        click(sel)
        check("#metrics")
        assert q(sel).get_attribute("aria-pressed") == "true"
    for i in range(q("details summary").count()):
        click("details summary", i)
        if not q("details").nth(i).evaluate("e=>e.open"):
            click("details summary", i)
    for i in range(q("a[download]").count()):
        dl("a[download]", i)
    click("#rupee")
    assert q("#instrument").input_value() == "USDINR"
    for market in q("#instrument option").evaluate_all("els=>els.map(e=>e.value)"):
        select("#instrument", market)
        assert q("#grid button").count() == 20
        for i in range(20):
            name = q("#grid button").nth(i).inner_text()
            click("#grid button", i)
            assert check("#title") == name
            check("#metrics")
    keys = q("#fx button").evaluate_all("els=>els.map(e=>[e.dataset.pair,e.dataset.k])")
    assert len(keys) == 126
    for pair, k in keys:
        click(f'[data-pair="{pair}"][data-k="{k}"]')
        assert q("#instrument").input_value() == pair and q("#rule").input_value() == k
        check("#metrics")
    q("#svg").hover()
    expect(q("#tip")).to_be_visible()
    snap("five-minute-study")
    widths()


@test
def technical():
    goto("/backtest", "#results")
    click("[data-chart=price]")
    check("#legend", "75 / 75")
    for style in ("line", "candles"):
        click(f"[data-style={style}]")
        expect(q(f"[data-style={style}]")).to_have_class(re.compile("active"))
    for key, label in (("ema", "EMA5"), ("rsi", "RSI(14)"), ("bb", "BB("), ("sma20", "SMA20")):
        for _ in range(2):
            click(f"[data-ind={key}]")
            active = "active" in q(f"[data-ind={key}]").get_attribute("class").split()
            assert (label in check("#legend")) == active
    click("[data-n='30']")
    click("#zoomIn")
    check("#legend", "21 / 75")
    assert not q("#range .active").count()
    click("#zoomOut")
    check("#legend", "29 / 75")
    click("#zoomReset")
    check("#legend", "75 / 75")
    widths()
    snap("technical")
    # Close-only option CSVs should never be presented as candlesticks.
    select("#source", "csv")
    with p.expect_file_chooser() as file:
        click("#upload")
    with p.expect_response("**/api/import") as response:
        file.value.set_files(Path(__file__).resolve().parents[1] / "examples/nifty.csv")
    assert response.value.ok
    run("#submit", "/api/backtest")
    click("[data-chart=price]")
    check("#legend", "Line only")
    expect(q("[data-style=candles]")).to_be_disabled()
    assert not re.search("NaN|Infinity", q("#chart").inner_html())
    q("#plot").hover()
    check("#tip", "O —")


@test
def chart_controls():
    goto("/backtest", "#results")
    click("[data-chart=price]")
    click("#changeTimeframe")
    expect(q("#interval")).to_be_focused()
    chart = q("#chart")
    box = chart.bounding_box()
    x, y = box["x"] + box["width"] * .52, box["y"] + 75
    p.mouse.move(x, y)
    p.mouse.wheel(0, -160)
    check("#legend", "60 / 75")
    p.mouse.move(x - 1, y)
    before = check("#tip")
    p.mouse.down()
    p.mouse.move(x + 120, y, steps=6)
    p.mouse.up()
    p.mouse.move(x, y)
    assert check("#tip") != before

    def tool(name):
        return p.get_by_role("button", name=name, exact=True)

    tool("Level").click()
    p.mouse.click(x, y)
    expect(q(".chart-drawings line")).to_have_count(1)
    tool("Trend line").click()
    p.mouse.click(x - 40, y + 25)
    p.mouse.click(x + 45, y - 25)
    expect(q(".chart-drawings line")).to_have_count(2)
    tool("Undo drawing").click()
    expect(q(".chart-drawings line")).to_have_count(1)
    tool("Fit").click()
    check("#legend", "75 / 75")
    expect(q(".chart-drawings line")).to_have_count(1)

    goto("/kraken", "#rows tr")
    click("#restart")
    position = check("#position", "Flat")
    select("#chartInterval", "15")
    expect(q("#chart")).to_have_attribute("aria-label", re.compile("15-minute"))
    q("#chart").hover(position={"x": 45, "y": 55})
    check("#tooltip", "Forming")
    assert q("#seek").input_value() == "0"
    assert check("#position") == position
    click("#endbar")
    select("#chartInterval", "30")
    expect(q("#chart")).to_have_attribute("aria-label", re.compile("30-minute"))
    tool("Zoom in").click()
    tool("Fit").click()
    check("#position", "Exit")


@test
def live_chart_fixture():
    def market_bars(route):
        interval = parse_qs(urlsplit(route.request.url).query)["interval"][0]
        step = int(interval.removesuffix("m"))
        start = datetime(2026, 12, 18, 9, 15)
        candles = [
            {"t": (start + timedelta(minutes=step * i)).isoformat(),
             "o": 25000 + i, "h": 25003 + i, "l": 24998 + i, "c": 25001 + i, "v": 100 + i}
            for i in range(18)
        ]
        route.fulfill(json={
            "symbol": "NIFTY", "interval": interval, "label": "NIFTY 50", "group": "India",
            "hours": "IST", "decimals": 2, "currency": "INR", "source": "QA fixture",
            "last_price": candles[-1]["c"], "change": 17, "change_pct": 0.068,
            "session_high": max(c["h"] for c in candles), "session_low": candles[0]["l"],
            "updated_at": "18 Dec 2026 10:40 IST", "is_live": False, "data_status": "SIMULATED",
            "closed_bars": len(candles) - 1, "candles": candles, "snapshot": "fixture",
            "ema_fast": [c["c"] for c in candles], "ema_slow": [c["o"] for c in candles],
        })
    p.route("**/api/live/candles?*", market_bars)
    goto("/live", "#tfGroup button")
    check("#sSource", "QA fixture")
    check("#liveBadgeText", "SIMULATED")
    click("#toggleAuto")
    canvas = q("#liveCanvas")
    canvas.hover(position={"x": canvas.bounding_box()["width"] - 80, "y": 95})
    check("#chartTooltip", "Forming")
    p.get_by_role("button", name="Level", exact=True).click()
    canvas.click(position={"x": 180, "y": 95})
    expect(q(".chart-drawings line")).to_have_count(1)
    p.get_by_role("button", name="15M", exact=True).click()
    expect(p.get_by_role("button", name="15M", exact=True)).to_have_attribute("aria-pressed", "true")
    check("#sSource", "QA fixture")
    expect(q(".chart-drawings line")).to_have_count(1)
    p.get_by_role("button", name="Zoom in", exact=True).click()
    p.get_by_role("button", name="Latest", exact=True).click()
    p.get_by_role("button", name="Fit", exact=True).click()


@test
def live():
    goto("/live", "#marketPicker button")
    check("#lastPrice", "₹")
    click("#toggleGuide")
    expect(q("#beginnerGuide")).to_be_visible()
    click("#toggleGuide")
    click("#toggleAuto")
    check("#toggleAuto", "PAUSED")
    for i in range(q(".sym-btn").count()):
        with p.expect_response("**/api/live/candles?*") as response:
            click(".sym-btn", i)
        payload = response.value.json()
        check("#symLabel", payload["label"])
        check("#lastPrice", "₹" if payload["currency"] == "INR" else "$")
        if payload["symbol"] in ("BTCUSDT", "NIFTY"):
            for j in range(q("#tfGroup button").count()):
                with p.expect_response("**/api/live/candles?*") as timeframe:
                    click("#tfGroup button", j)
                assert timeframe.value.json()["interval"].upper() == q("#tfGroup .active").inner_text()
            for j in range(q(".cap-chip").count()):
                click(".cap-chip", j)
                assert int(q("#btCapital").input_value()) > 0
    click("#showEma")
    click("#showEma")
    q("#liveCanvas").hover()
    check("#chartTooltip", "O ")
    for strategy in ["rsi", "channel", "supertrend", "bollinger", "ema"]:
        select("#btStrategy", strategy)
        with p.expect_response("**/api/live/backtest?*") as response:
            click("#runBtBtn")
        assert response.value.ok, response.value.text()
        assert "snapshot=" in response.value.url
        expect(q("#btResult")).to_be_visible()
        check("#btBars", "60")
        check("#btResult")
        if strategy != "ema":
            click("#clearMarkers")
            expect(q("#btResult")).to_be_hidden()
    snap("live", True)
    widths()
    fill("#btCapital", "0")
    expect(q("#btResult")).to_be_hidden()
    click("#runBtBtn")
    check("#btError", "capital")
    p.route("**/api/live/candles?*", lambda r: r.fulfill(status=503, body="Unavailable"))
    click(".sym-btn", 0)
    check("#liveBadgeText", "DISCONNECTED")
    assert q("#lastPrice").inner_text() == "—"
    expect(q("#runBtBtn")).to_be_disabled()
    assert q("#liveCanvas").evaluate("c=>!c.getContext('2d').getImageData(0,0,c.width,c.height).data.some(Boolean)")
    p.unroute("**/api/live/candles?*")
    click("#refreshBtn")
    check("#lastPrice", "₹")
    expect(q("#runBtBtn")).to_be_enabled()
    pending = []
    p.route("**/api/live/backtest?*", lambda r: pending.append(r))
    with p.expect_request("**/api/live/backtest?*"):
        click("#runBtBtn")
    click(".sym-btn", 1)
    check("#symLabel", "Bank NIFTY")
    check("#lastPrice", "₹")
    assert pending
    pending[0].continue_()
    p.unroute("**/api/live/backtest?*")
    with p.expect_response("**/api/live/backtest?*") as latest:
        click("#runBtBtn")
    assert latest.value.json()["symbol"] == "BANKNIFTY"
    expect(q("#btResult")).to_be_visible()
    select("#btStrategy", "rsi")
    expect(q("#btResult")).to_be_hidden()
    click("#toggleAuto")
    check("#toggleAuto", "ON")


@test
def backtest():
    goto("/backtest", "#results")
    check("#instrumentSummary", "NIFTY 50")
    check("#caption")
    snap("nifty", True)
    for i in range(q("[data-info]").count()):
        click("[data-info]", i)
        check("#dialog")
        click("#closeDialog")
    click("[data-chart=dd]")
    check("#legend", "Drawdown")
    click("[data-chart=price]")
    check("#legend", "CE")
    q("#plot").hover()
    check("#tip", "PE")
    for i in range(q("[data-n]").count()):
        click("[data-n]", i)
        assert q("[data-n]").nth(i).evaluate("e=>e.classList.contains('active')")
    click("[data-chart=equity]")
    for table in ["events", "stats", "trades"]:
        click(f"[data-table={table}]")
        check("#table")
        dl("#export")
        if q('[data-page="1"]').count():
            click('[data-page="1"]')
            click('[data-page="-1"]')
    for i in range(q("tr[data-detail]").count()):
        click("tr[data-detail]", i)
        check("#dialog", "Expiry")
        click("#closeDialog")
    click("#risk summary")
    select("#costModel", "bps")
    fill("#fee", "0")
    select("#direction", "PE")
    fill("#lots", "2")
    fill("#square_off", "14:30")
    result = run("#submit", "/api/backtest")
    assert result["trades"] and all(
        t["right"] == "PE" and t["exit"][11:16] <= "14:30" for t in result["trades"]
    )
    check("#metrics")
    click("#defaults")
    select("#direction", "CE")
    click("#undoSettings")
    assert q("#direction").input_value() == "PE"
    click("[data-open=history]")
    click(".historyitem", -1)
    expect(q("#dialog")).to_be_hidden()
    expect(q("#compare")).to_be_enabled()
    click("#compare")
    q("#cmpSave").wait_for()
    dl("#cmpSave")
    snap("compare")
    choices = q("[data-apply]").evaluate_all("els=>els.map(e=>e.dataset.apply)")
    assert choices
    for k in choices:
        with p.expect_response(f"**/strategy/{k}") as response:
            click(f'[data-apply="{k}"]')
        assert response.value.ok
        expect(q("#strategy")).to_have_value(k)
        check("#metrics")
        click("#compare")
        q("#cmpSave").wait_for()
    click("#closeDialog")
    click("[data-open=history]")
    click(".historyitem")
    expect(q("#dialog")).to_be_hidden()
    widths()
    p.set_viewport_size(dict(width=390, height=844))
    if not q("#setup").is_visible():
        click("#collapse")
    expect(q("#setup")).to_be_visible()
    click("#collapse")
    expect(q("#setup")).to_be_hidden()
    snap("mobile-backtester")


@test
def pagination():
    goto("/backtest", "#results")
    click("#instrumentSummary [data-open=nifty]")
    check("#dialog", "NIFTY")
    click("#closeDialog")
    click("[data-market=Crypto]")
    select("#source", "sample")
    select("#strategy", "ema")
    fill("#start", "2025-01-01")
    fill("#end", "2026-12-01")
    result = run("#submit", "/api/backtest")
    check("#caption", "Generated")
    assert len(result["trades"]) > 8
    for table in ("events", "trades"):
        click(f"[data-table={table}]")
        pages = set()
        while True:
            label = check(".pagination span")
            assert label not in pages
            pages.add(label)
            if q('[data-page="1"]').is_disabled():
                break
            click('[data-page="1"]')
        snap("last-" + table)
        while not q('[data-page="-1"]').is_disabled():
            click('[data-page="-1"]')
        check(".pagination span", "1–8")
        log("verified", table + " pages", len(pages))


@test
def imports():
    goto("/", "#results")
    click("header [data-open=help]")
    check("#dialog", "Vantage")
    assert "Strata/execution/strategy.py" in dl("#dialog a[download]")
    click("#dialog [data-open=nifty]")
    check("#dialog", "NIFTY")
    click("#closeDialog")
    click("footer [data-open=help]")
    click("#dialog [data-open=csvHelp]")
    dl("#dialog a[download]")
    dl("[data-example=bars]")
    dl("[data-example=book]")
    click("#closeDialog")
    click("[data-open=strategies]")
    click("#dialog [data-open=nifty]")
    click("#closeDialog")
    click("#setup [data-open=nifty]")
    click("#closeDialog")
    for market, filename in [
        ("NIFTY", "nifty.csv"),
        ("Crypto", "trades.csv"),
        ("NSE", "depth.csv"),
    ]:
        click(f"[data-market={market}]")
        select("#source", "csv")
        click("#setup [data-open=csvHelp]")
        click("#closeDialog")
        with p.expect_file_chooser() as file:
            click("#upload")
        with p.expect_response("**/api/import") as response:
            file.value.set_files(Path(__file__).resolve().parents[1] / "examples" / filename)
        assert response.value.ok, response.value.text()
        expect(q("#submit")).to_be_enabled()
        res = run("#submit", "/api/backtest")
        log("replay", filename, [res["name"], len(res["curve"]), len(res["trades"])])
        check("#caption")
        if q("#bench").is_visible():
            click("#bench")
    click("#defaults")
    select("#strategy", "keltner")
    fill("#kc_period", "11")
    click("#openQuant")
    q("#rows tr").first.wait_for(timeout=35000)
    assert q("#kc_period").input_value() == "11" and q("#rule0").input_value() == "keltner"
    check("#stats")


@test
def public():
    goto("/", "#results")
    failures = []
    for market in ["NSE", "Crypto", "Forex"]:
        click(f"[data-market={market}]")
        with p.expect_response("**/api/backtest", timeout=50000) as response:
            click("#submit")
        expect(q("#submit")).to_be_enabled()
        if not response.value.ok:
            failures.append(market)
            check("#formError")
            snap("public-" + market)
        else:
            check("#caption")
            check("#metrics")
            if q("#bench").is_visible():
                click("#bench")
            for i in range(q("[data-n]").count()):
                click("[data-n]", i)
    assert not failures, failures


@test
def quant():
    goto("/quant", "#rows tr")
    check("#stats", "234")
    check("#validationStats", "234 / 246")
    click("#help")
    check("#content", "NIFTY")
    click("#closeModal")
    click("#method")
    click("#closeModal")
    click("[data-mode=drawdown]")
    q("#equity").hover()
    expect(q("#hover")).to_be_visible()
    click("[data-mode=equity]")
    for sel in ["#keys button", "#rows button"]:
        for i in [1, 2, 0]:
            click(sel, i)
            check("#title")
    click("#paperPlan")
    check("#content", "Set a stop loss")
    click("#closeModal")
    select("#filter", "unpriced")
    check("#count", "12")
    click("#next")
    click("#ledger button")
    check("#content", "Skipped")
    click("#closeModal")
    click("#prev")
    assert len(dl("#exportTrades")) == 13
    select("#template", "strength")
    click("#add")
    for i in [2, 1, 0]:
        click(f'[data-remove="{i}"]')
        click("#add")
    click("#reset")
    click("#ruleList summary")
    click("#ruleList summary", 1)
    click("#more summary")
    select("#first_entry", "10:00")
    click("#save")
    fill("#nickname", "Midmorning NIFTY")
    click("#saveForm button")
    click("#reset")
    click("#saved")
    click("[data-load]")
    assert q("#first_entry").input_value() == "10:00"
    click("#saved")
    click("[data-delete]")
    assert q("[data-load]").count() == 0
    click("#closeModal")
    click("#revert")
    assert q("#first_entry").input_value() == "09:20"
    fill("#stop_pct", "20")
    fill("#target_pct", "40")
    select("#coverageMode", "common")
    result = run("#execute", "/api/quant")
    assert result["results"][0]["trades"] == 181
    check("#foldRows", "7 / 62")
    snap("quant-lab", True)
    assert len(dl("#downloadFolds")) == 4
    assert len(dl("#excludedDates")) == 176
    assert len(dl("#exportResults")) == 4
    for typ in ["sl", "tp", "time", "filled", "all"]:
        select("#filter", typ)
        check("#count")
        click("#ledger button")
        check("#content", "Exit rule")
        click("#closeModal")
    for i in [0, 1, 2]:
        click("#keys button", i)
        click("#paperPlan")
        fill("#planSpread", "1")
        plan = dl("#planForm button")
        assert plan["rules"] == [["rsi", "bollinger"], ["rsi"], ["bollinger"]][i]
    select("#market", "XAUUSD")
    fill("#stop_pct", "0.3")
    fill("#target_pct", "0.6")
    select("#template", "single")
    select("#rule0", "channel")
    run("#runAgain", "/api/quant")
    check("#stats", "258")
    click("#paperPlan")
    assert dl("#planForm button")["market"] == "XAUUSD"
    widths()
    p.set_viewport_size(dict(width=390, height=850))
    q("#stats").scroll_into_view_if_needed()
    snap("mobile-quant")


@test
def kraken():
    goto("/kraken", "#rows tr")
    # Keep the archived sample stable after a public refresh adds sessions.
    click("#edit")
    fill("#from", "2026-08-06")
    fill("#through", "2026-12-19")
    run("#submit", "/api/kraken")
    expect(q("#setup")).to_be_hidden()
    check("#metrics", "95")
    click("#restart")
    assert q("#historyArea").is_hidden()
    check("#position", "Flat")
    click("#step")
    assert q("#seek").input_value() == "1"
    select("#speed", "220")
    click("#play")
    p.wait_for_timeout(820)
    click("#play")
    assert int(q("#seek").input_value()) > 1
    click("#jump")
    check("#explain", "scheduled")
    click("#entry")
    assert q("#historyArea").is_hidden()
    check("#position", "Short")
    click("#endbar")
    check("#position", "14.84")
    snap("kraken", True)
    click("#earlier")
    click("#later")
    for button in ("#help", "#assumptions"):
        click(button)
        click("#method [data-close]")
    click("#rules")
    click("#setup [data-close]")
    click("#edit")
    for i in [2, 1, 0]:
        click(f'[data-del="{i}"]')
        click("#add")
    select("#preset", "flow")
    click("#add")
    select("#rule1", "nr7")
    select("#required", "2")
    click("#weekends")
    click("#weekends")
    click("#setup [data-close]")
    click("#edit")
    select("#model", "print")
    run("#submit", "/api/kraken")
    expect(q("#setup")).to_be_hidden()
    check("#metrics", "54")
    assert len(dl("#csv")) == 97
    click("#next")
    click("#previous")
    count = 0
    while True:
        for i in range(q("#rows button").count()):
            k = q("#rows tr").nth(i).get_attribute("data-day")
            click("#rows button", i)
            assert q("#date").input_value() == k
            count += 1
        if q("#next").is_disabled():
            break
        click("#next")
    assert count == 96, count
    widths()
    click("#sync")
    expect(q("#sync")).to_be_enabled(timeout=90000)
    msg = check("#notice")
    assert "Checked" in msg, msg


@test
def monitor():
    goto("/monitor", "#step:enabled")
    check("#readings", "09:15")
    click("#help")
    check("#guide", "Forward testing")
    click("#close")
    click("#step")
    check("#stamp", "1 / 72")
    click("#play")
    expect(q("#play")).to_contain_text("Pause")
    expect(q("#stamp")).not_to_have_text("1 / 72 bars")
    click("#play")
    expect(q("#play")).to_have_text("Play")
    select("#speed", "250")
    click("#event")
    check("#activity", "25550 CE")
    check("#position", "181.60")
    snap("monitor-entry", True)
    p.reload()
    check("#state", "Open")
    click("#flatten")
    check("#activity", "Manual exit")
    expect(q("#flatten")).to_be_disabled()
    click("#finish")
    check("#stamp", "72 / 72")
    click("#loadPlan")
    check("#stamp", "0 / 72")
    click("#finish")
    check("#readings", "2,146.79")
    check("#activity", "15:15 exit")
    assert len(dl("#exportPaper")) == 6
    snap("monitor-time-exit", True)
    widths()
    p.set_viewport_size(dict(width=390, height=860))
    snap("monitor-mobile", True)
    p.set_viewport_size(dict(width=1366, height=950))
    for market in ["XAUUSD", "EURUSD", "NIFTY"]:
        select("#preset", market)
        expect(q("#step")).to_be_disabled()
        click("#loadPlan")
        check("#stamp", "0 / 72")
        click("#finish")
        check("#stamp", "72 / 72")
        check("#readings")
        check("#activity", "Entry")
        snap("replay-" + market, True)
    click("#viewLedger")
    check("#health", "Disconnected")
    click("#how")
    check("#guide", "monitor-db")
    click("#close")
    click("#refresh")
    check("#health", "Disconnected")
    click("#viewPaper")
    check("#readings", "2,146.79")
    click("nav a[href='/quant']")
    q("#rows tr").first.wait_for(timeout=40000)
    fill("#stop_pct", "20")
    fill("#target_pct", "40")
    run("#execute", "/api/quant")
    click("#paperPlan")
    file = dl("#planForm button")
    click("#paperPlan")
    click("#tryPaper")
    p.wait_for_url("**/monitor")
    check("#strategy", "2 of 2")
    click("#loadPlan")
    check("#stamp", "0 / 72")
    click("#finish")
    check("#stamp", "72 / 72")
    check("#activity")
    select("#preset", "EURUSD")
    with p.expect_file_chooser() as chooser:
        click("#import")
    chooser.value.set_files(
        {"name": "plan.json", "mimeType": "application/json", "buffer": json.dumps(file).encode()}
    )
    check("#strategy", "2 of 2")
    click("#loadPlan")
    check("#stamp", "0 / 72")
    click("#event")
    check("#activity", "Signal")
    snap("import-plan", True)


@test
def recovery():
    goto("/monitor", "#step:enabled")
    click("#viewDrill")
    check("#stageTitle", "Paper entry")
    check("#scope", "Drill · step 1")
    check("#balance", "28.92")
    check("#available", "971.08")
    expect(q("#previousStep")).to_be_disabled()
    click("#nextStep")
    check("#stageTitle", "Quote lost")
    check("#timeline", "price feed")
    check("#available", "Waiting for a reliable mark")
    click("#nextStep")
    check("#alerts", "Stale")
    click("#onlyAlerts")
    expect(q("#alerts .good")).to_have_count(0)
    check("#alerts", "Stale")
    snap("quote-expired", True)
    click("#recoveryHelp")
    check("#checklist", "Keep new entries paused")
    snap("checklist")
    click("#closeRecovery")
    click("#onlyAlerts")
    click("#previousStep")
    check("#stageTitle", "Quote lost")
    for n, stage in enumerate(
        (
            "Paper entry",
            "Quote lost",
            "Heartbeat expired",
            "Monitor restarted",
            "Loss limit reached",
            "Flat and halted",
        )
    ):
        click("#steps button", n)
        check("#stageTitle", stage)
        check("#balance")
        check("#verdict")
        check("#available")
        check("#alerts")
        check("#timeline")
        if n == 3:
            check("#available", "119.58")
            check("#alerts", "80%")
            snap("recovered", True)
        if n == 4:
            check("#records", "SELL")
            check("#alerts", "Kill switch active")
    check("#balance", "1,288.35")
    check("#used", "128.8% used")
    check("#verdict", "Blocked")
    check("#positions", "No open positions.")
    assert q("#pending").is_hidden()
    assert len(dl("#exportChecks")) == 8
    assert len(dl("#exportHistory")) == 7
    assert len(dl("#exportLedger")) == 3
    click("#dailyTab")
    check("#records", "-1288.35")
    assert len(dl("#exportLedger")) == 2
    click("#ordersTab")
    snap("halt", True)
    widths()
    p.set_viewport_size(dict(width=390, height=844))
    snap("halt-mobile", True)
    click("#nextStep")
    check("#stageTitle", "Paper entry")
    click("#steps button", 5)
    click("#viewLedger")
    check("#health", "Disconnected")
    expect(q("#report")).to_be_hidden()
    click("#viewPaper")
    check("#readings", "09:15")
    click("#viewDrill")
    check("#stageTitle", "Flat and halted")


@test
def ledger():
    goto("/monitor", "#step:enabled")
    click("#viewLedger")
    check("#health", "Stale")
    check("#records", "NIFTY")
    check("#balance", "Pending orders")
    check("#pending", "SUBMITTED")
    check("#verdict", "Blocked")
    check("#alerts", "unresolved order")
    check("#alerts", "overdue")
    expect(q("#exportHistory")).to_be_disabled()
    click("#onlyAlerts")
    check("#alerts", "Settlement")
    click("#onlyAlerts")
    dl("#exportChecks")
    click("#recoveryHelp")
    check("#checklist", "Zerodha")
    click("#closeRecovery")
    snap("ledger", True)
    select("#poll", "0")
    click("#refresh")
    check("#health", "Stale")
    dl("#exportLedger")
    click("#dailyTab")
    check("#records", "2026-12-17")
    dl("#exportLedger")
    click("#ordersTab")
    select("#broker", "vantage_mt5")
    check("#records", "XAUUSD")
    select("#mode", "live")
    check("#context", "Live")
    check("#scope", "Vantage MT5 · Live")
    check("#alerts", "Intraday window")
    expect(q("#exportHistory")).to_be_disabled()
    check("#records", "No records")
    expect(q("#exportLedger")).to_be_disabled()
    select("#mode", "dry_run")
    check("#context", "Paper")
    select("#broker", "zerodha")
    check("#health", "Stale")
    widths()
    click("#viewPaper")


@test
def heartbeat():
    goto("/monitor", "#step:enabled")
    click("#viewLedger")
    check("#health", "Healthy")
    check("#limits", "1,000.00")
    check("#balance", "Floating P&L")
    expect(q("#balance div").filter(has_text="Floating P&L").locator("strong")).to_have_text(
        "₹0.00"
    )
    check("#context", "Last heartbeat")
    with p.expect_response("**/api/monitor?*", timeout=14000) as refreshed:
        p.wait_for_timeout(50)
    data = refreshed.value.json()
    assert data["health"] == "Healthy" and 0 <= data["age"] <= 5
    log("poll", "Latest heartbeat", data["heartbeat"])
    check("#context", "Last heartbeat")
    check("#records", "No records")
    check("#timeline", "Monitor started.")
    check("#verdict", "Review")
    check("#available", "1,000.00")
    dl("#exportHistory")
    dl("#exportChecks")
    snap("heartbeat", True)


@test
def signals():
    goto("/quant", "#ledger button")
    seen = set()
    while True:
        for i in range(q("#ledger button").count()):
            date = q("#ledger button").nth(i).inner_text()
            assert date not in seen, date
            click("#ledger button", i)
            check("#modalTitle", date)
            check("#content", "Price source")
            seen.add(date)
            click("#closeModal")
        if q("#next").is_disabled():
            break
        click("#next")
    log("verified", "Distinct signal dates", len(seen))
    assert len(seen) == 246, len(seen)


@test
def navigation():
    for path in ["/backtest", "/quant", "/kraken"]:
        goto(path, "nav")
        widths()
        click("nav a[href='/monitor']")
        p.wait_for_url("**/monitor")
        check("#readings", "09:15")
        click(f"nav a[href='{path}']")
        p.wait_for_url("**" + path)
    goto("/monitor", "#step:enabled")
    assert "Strata/web/monitor.js" in dl("a[href='/source.zip']")
    click("a.link[href='/quant']")
    check("#stats", "234")


def inspect_chart(name):
    widths()
    p.evaluate("window.scrollTo(0,0)")
    snap(name, True)
    click("#drawdown")
    q("#equity").hover()
    check("#hover", "%")
    snap(name + "-risk")
    click("#growth")
    expect(q("#growth")).to_have_attribute("aria-pressed", "true")
    p.set_viewport_size(dict(width=390, height=900))
    q("#results").evaluate("e=>e.scrollIntoView()")
    snap(name + "-mobile")
    p.set_viewport_size(dict(width=1366, height=950))


@test
def optimizer():
    goto("/research", "#table tbody tr")
    check("#metrics", "22,100.51")
    check("#winner", "Fast EMA 3 · Slow EMA 34")
    check("#coverage", "47 sessions excluded")
    check("#tableNote", "172 of 172")
    check("#table")
    check("#trades")
    inspect_chart("optimizer")
    click("#help")
    check("#guide", "training")
    click("#closeGuide")
    training = dl("#exportTable")
    assert len(training) == 10
    assert float(training[1][training[0].index("net")]) == 106760.43
    assert len(dl("#gapsCsv")) == 48
    daily, trades = dl("#dailyCsv"), dl("#tradesCsv")
    assert len(daily) == len(trades) == 28
    assert round(sum(float(r[trades[0].index("pnl")]) for r in trades[1:]), 2) == 22100.51
    assert float(daily[-1][daily[0].index("equity")]) == 122100.51
    log("verified", "Optimizer trade sum and daily equity", "22100.51 / 122100.51")
    assert "Strata/core/research.py" in dl("a[href='/source.zip']")
    click("#openLab")
    p.wait_for_url("**/quant?winner=1")
    check("#stats", "22.10%")
    assert q("#start").input_value() == "2026-09-01"
    click("#ruleList summary")
    assert q("#fast").input_value() == "3" and q("#slow").input_value() == "34"
    snap("optimizer-inspect")
    click("#save")
    fill("#nickname", "Saved optimizer winner")
    click("#saveForm button")
    click("#reset")
    click("#saved")
    click("[data-load]")
    click("#portfolioLink")
    check("#allocations", "Trained through 2026-08-31")
    check("#table", "Quant Lab")
    fill("#start", "2026-08-01")
    click("#saveMix")
    check("#warning", "training period")
    click("#run")
    check("#warning", "training period")
    click("#labLink")
    check("#stats", "234")
    click("#saved")
    click("[data-load]")
    select("#market", "XAUUSD")
    click("#save")
    fill("#nickname", "Gold study")
    click("#saveForm button")
    click("#optimizerLink")
    q("#table tbody tr").first.wait_for(timeout=60000)
    check("#resultTitle", "XAU/USD")
    select("#setup", "lib1")
    assert q("#setup option:checked").inner_text() == "Gold study"
    select("#axis2", "fast")
    click("#run")
    check("#warning", "different parameters")
    select("#axis2", "")
    fill("#values1", "4,,6")
    click("#run")
    check("#warning", "numbers separated")
    fill("#values1", "3,4,5")
    select("#objective", "adjusted")
    select("#split", "60")
    search = run("#runAgain", "/api/research/optimize")
    assert len(search["ranking"]) == 3
    check("#tableNote", "minus drawdown")
    check("#metrics")
    select("#setup", "rsi")
    select("#axis1", "stop_pct")
    select("#axis2", "target_pct")
    select("#objective", "drawdown")
    fill("#minimum", "300")
    click("#run")
    check("#warning", "Too few comparable")
    fill("#minimum", "5")
    run("#run", "/api/research/optimize")
    check("#tableNote", "lowest drawdown")
    click("#resetResearch")
    search = run("#run", "/api/research/optimize")
    assert search["winner"]["slow"] == 34
    expect(q("#dirty")).to_be_hidden()
    check("#winner", "Fast EMA 3")
    click("#toMix")
    check("#heading", "Portfolio backtest")
    check("#allocations", "Trained through 2026-08-31")
    expect(q("#table tbody tr")).to_have_count(4, timeout=40000)
    assert q("#start").input_value() == "2026-09-01"
    check("#table", "Optimized")
    snap("optimizer-portfolio", True)
    fill("#start", "2026-08-01")
    click("#run")
    check("#warning", "training period")
    click("#optimizerLink")
    check("#winner", "Fast EMA 3")
    click("#toMix")
    check("#warning", "already in the portfolio")
    click("#labLink")
    check("#stats", "234")


@test
def portfolio():
    goto("/research#portfolio", "#table tbody tr")
    check("#metrics", "103.96")
    check("#metrics", "35.83%")
    check("#coverage", "235 of 244")
    check("#table", "4.622")
    check("#correlations", "-0.234")
    check("#trades")
    inspect_chart("portfolio")
    assert len(dl("#exportMatrix")) == 4
    allocations = dl("#exportTable")
    assert len(allocations) == 4
    ledger, daily = dl("#tradesCsv"), dl("#dailyCsv")
    assert len(ledger) == 706 and len(daily) == 236
    total = 0
    for r in ledger[1:]:
        trade = dict(zip(ledger[0], r))
        weight = [40, 35, 25][int(trade["leg"]) - 1]
        base = 100000 if trade["market"] == "NIFTY" else 10000
        total += float(trade["pnl"]) * weight / base
    assert round(total, 6) == 3.958046
    assert round(float(daily[-1][daily[0].index("index")]) - 100, 6) == round(total, 6)
    log("verified", "Portfolio return from all 705 trades", round(total, 6))
    dl("#gapsCsv")
    click("#loadMix")
    check("#warning", "No portfolio saved")
    fill('[data-weight="0"]', "20")
    click("#saveMix")
    check("#warning", "100%")
    click("#run")
    check("#warning", "100%")
    click("#equalize")
    check("#total", "100.00%")
    for count in range(3, 6):
        click("#addLeg")
        assert q("[data-remove]").count() == count + 1
    expect(q("#addLeg")).to_be_disabled()
    for i in [5, 4, 3, 2, 1, 0]:
        click(f'[data-remove="{i}"]')
        if i == 2:
            expect(q("[data-remove]").first).to_be_disabled()
        if i <= 2:
            click("#addLeg")
    click("#resetResearch")
    q('[data-model="1"]').select_option("macd")
    log("select", "Strategy 2", "MACD")
    q('[data-market="1"]').select_option("GBPUSD")
    log("select", "Market 2", "GBP/USD")
    click("#equalize")
    fill("#halt", "1")
    click("#saveMix")
    check("#savedNote", "Mix saved")
    p.reload()
    q("#table tbody tr").first.wait_for()
    click("#loadMix")
    check("#savedNote", "loaded")
    assert q('[data-market="1"]').input_value() == "GBPUSD"
    result = run("#runAgain", "/api/research/portfolio")
    assert result["halt"] and result["active_days"] < len(result["daily"])
    check("#coverage", "Halt triggered")
    check("#metrics")
    snap("portfolio-halted", True)
    click("#resetResearch")
    run("#run", "/api/research/portfolio")
    check("#metrics", "103.96")
    click("#optimizerLink")
    check("#resultTitle", "Out-of-sample")
    click("#portfolioLink")
    check("#metrics", "103.96")
    click("#labLink")
    check("#stats", "234")
    click("#portfolioLink")
    check("#allocations", "Quant Lab")
    check("#table", "Quant Lab")
    check("#metrics")


@test
def grids():
    """Exercise every single-signal preset using the full gold archive."""
    goto("/research", "#table tbody tr")
    keys = q("#setup optgroup option").evaluate_all("items=>items.map(item=>item.value)")
    assert len(keys) == 20
    select("#market", "XAUUSD")
    for key in keys:
        select("#setup", key)
        log("grid", key, [q("#values1").input_value(), q("#values2").input_value()])
        result = run("#run", "/api/research/optimize")
        assert result["winner"]["rules"] == [key]
        assert result["winner"]["market"] == "XAUUSD"
        assert result["training"]["end"] < result["winner"]["start"]
        assert len(result["ranking"]) == 9
        check("#winner")
        check("#tableNote")
        check("#metrics")
        check("#coverage")
        log(
            "holdout",
            key,
            {k: result["test"][k] for k in ["net", "pct", "trades", "dd", "sessions", "calendar"]},
        )
    log("verified", "Optimizer presets", len(keys))


@test
def walk():
    goto("/research#walk", "#rankTable tbody tr")
    check("#metrics", "20,902.44")
    check("#metrics", "19.45%")
    check("#coverage", "47 test sessions")
    check("#table", "13,371.86")
    check("#tableNote", "Training starts")
    inspect_chart("walk")
    click("#help")
    check("#guide", "Rolling keeps")
    click("#closeGuide")
    for i in range(1, 5):
        select("#foldSelect", str(i))
        check("#foldDates")
        check("#foldNote", "Fast EMA 3")
        check("#rankTable")
    windows = dl("#exportTable")
    assert len(windows) == 5
    assert len(dl("#exportRanks")) == 37
    assert len(dl("#dailyCsv")) == 77
    trades = dl("#tradesCsv")
    gaps = dl("#gapsCsv")
    assert sum(row[gaps[0].index("period")] == "test" for row in gaps[1:]) == 47
    assert len(trades) == 77
    fills = [dict(zip(trades[0], r)) for r in trades[1:]]
    assert len({t["day"] for t in fills}) == 76
    assert all(t["exit"] == "15:15" for t in fills)
    for row in windows[1:]:
        item = dict(zip(windows[0], row))
        assert item["trained_through"] < item["test_start"]
        w = [t for t in fills if t["window"] == item["window"]]
        assert all(item["test_start"] <= t["day"] <= item["test_end"] for t in w)
        net = round(sum(float(t["pnl"]) for t in w), 2)
        assert net == float(item["net"])
        log("verified", "Window " + item["window"], [len(w), net])
    click("#riskOpen")
    check("#riskMetrics", "23.60%")
    check("#riskSource", "76 daily outcomes")
    check("#rangeNote", "-25.42%")
    snap("walk-simulations")
    assert len(dl("#exportPaths")) == 1001
    assert len(dl("#exportBands")) == 61
    click("#riskDone")
    select("#windowMode", "rolling")
    expect(q("#riskOpen")).to_be_disabled()
    fill("#foldCount", "8")
    fill("#end", "2026-01-02")
    click("#run")
    check("#warning", "two sessions")
    click("#resetResearch")
    select("#market", "XAUUSD")
    select("#windowMode", "rolling")
    fill("#foldCount", "3")
    select("#split", "60")
    report = run("#runAgain", "/api/research/walk")
    assert len(report["folds"]) == 3
    assert len({r["train_calendar"] for r in report["folds"]}) == 1
    check("#tableNote", "initial number")
    check("#metrics")
    check("#table")
    snap("rolling-gold", True)
    click("#optimizerLink")
    check("#resultTitle", "Out-of-sample")
    click("#walkLink")
    check("#tableTitle", "rolling")
    click("#portfolioLink")
    check("#resultTitle", "Portfolio performance")
    click("#walkLink")
    check("#tableTitle", "rolling")
    click("#labLink")
    check("#stats", "234")
    click("#walkLink")
    check("#assumptions", "RSI")
    check("#resultTitle", "Walk-forward")
    check("#metrics")


@test
def risk():
    goto("/research#portfolio", "#table tbody tr")
    click("#riskOpen")
    check("#riskSource", "235 daily outcomes")
    check("#riskMetrics", "49.00%")
    check("#riskMetrics", "17.50%")
    check("#rangeNote", "23.79%")
    snap("risk")
    q("#fan").hover()
    check("#fanTip", "Median")
    snap("risk-hover")
    for width in [1024, 850, 768, 390, 320]:
        p.set_viewport_size(dict(width=width, height=895))
        p.wait_for_timeout(140)
        excess = q("#riskDialog").evaluate("e=>e.scrollWidth-e.clientWidth")
        log("viewport", width, "dialog overflow " + str(excess))
        assert excess == 0
        if width == 390:
            snap("risk-mobile")
    p.set_viewport_size(dict(width=1366, height=950))
    paths = dl("#exportPaths")
    bands = dl("#exportBands")
    assert len(paths) == 1001 and len(bands) == 61
    rows = [dict(zip(paths[0], row)) for row in paths[1:]]
    assert sum(float(r["net_pct"]) < 0 for r in rows) == 490
    assert sum(bool(r["breach_day"]) for r in rows) == 175
    log("verified", "Losses / drawdown breaches", "490 / 175 of 1,000")
    fill("#block", "15")
    fill("#horizon", "10")
    click("#runRisk")
    check("#riskStatus", "Block length")
    fill("#paths", "500")
    fill("#block", "1")
    fill("#threshold", "5")
    fill("#seed", "121")
    first = run("#runRisk", "/api/research/simulate")
    assert len(first["paths"]) == 500
    assert len(first["bands"]) == 10
    check("#riskMetrics")
    check("#rangeNote")
    repeat = run("#runRisk", "/api/research/simulate")
    assert first == repeat
    log("verified", "Repeat with seed 121", "All 500 paths identical")
    fill("#seed", "122")
    other = run("#runRisk", "/api/research/simulate")
    assert other["paths"] != first["paths"]
    log("verified", "Different seed", "Results changed")
    run("#riskReset", "/api/research/simulate")
    check("#riskMetrics", "49.00%")
    click("#riskDone")
    fill("#halt", "1")
    result = run("#run", "/api/research/portfolio")
    assert result["active_days"] < 10
    click("#riskOpen")
    check("#riskStatus", "At least 10")
    snap("short-sample")
    click("#riskDone")
    click("#optimizerLink")
    check("#metrics", "22,100.51")
    click("#riskOpen")
    check("#riskSource", "27 daily outcomes")
    check("#riskMetrics", "3.20%")
    check("#riskNote", "incomplete sample")
    click("#riskDone")


@test
def structure():
    p.clock.install()
    p.add_init_script("""window.tones = [];
    const startTone = OscillatorNode.prototype.start;
    OscillatorNode.prototype.start = function(...args) {
        window.tones.push(this.frequency.value);
        return startTone.apply(this, args);
    };""")
    goto("/structure", "#history button")
    check("#stamp", "Generated demo")
    check("#decision", "15:15")
    check("#summaryStats", "PCR")
    check("#gamma", "Modeled GEX")
    check("#pressure", "Depth imbalance")
    check("#sectors", "Bank")
    check("#flows", "FII net")
    check("#news", "Demo wire")
    assert q("#chain tbody tr").count() == 17
    assert q("#history button").count() == 10
    widths()
    snap("structure-demo", True)
    p.set_viewport_size(dict(width=390, height=900))
    snap("structure-mobile", True)
    p.set_viewport_size(dict(width=1366, height=950))
    click("#prev")
    check("#clock", "15:10")
    click("#next")
    check("#clock", "15:15")
    click("#play")
    p.wait_for_timeout(900)
    click("#play")
    click("#end")
    click("#overlay")
    click("#overlay")
    for tf in ["15", "30", "60", "5"]:
        select("#tf", tf)
        q("#plot .desk-price").hover()
        check("#readout", "IST")
    for minutes in ["10", "15", "30", "60", "5"]:
        select("#period", minutes)
        check("#scope", minutes + "m")
    for topic in ["levels", "gamma", "flow", "signal"]:
        select("#topic", topic)
        check("#explain")
    for rule, num in [("flow", 4), ("break", 6), ("ema", 10)]:
        select("#rule", rule)
        assert q("#history button").count() == num
        log("verified", rule, num)
    click("#events button", 2)
    click("#end")
    click("#history button", 9)
    check("#clock", "10:20")
    check("#decision", "BUY")
    assert len(dl("#csv")) == 2
    click("#end")
    assert len(dl("#csv")) == 11
    with p.expect_download() as d:
        click("#save")
    raw = d.value.path().read_bytes()
    saved = json.loads(raw)
    assert len(saved["frames"]) == 72
    select("#source", "file")
    q("#file").set_input_files(dict(name="session.json", mimeType="application/json", buffer=raw))
    check("#note", "Generated example")
    expect(q("#desk")).to_be_visible()
    q("#file").set_input_files(dict(name="invalid.json", mimeType="application/json", buffer=b"{}"))
    check("#note", "Invalid session")
    expect(q("#desk")).to_be_hidden()
    select("#source", "archive")
    check("#stamp", "Archive")
    check("#chain", "No option chain")
    check("#decision", "SELL")
    export = dl("#csv")
    assert len(export) == 15
    for event in export[1:5]:
        log("verified", "Archive " + event[3], " ".join(event[4:9]))
    snap("structure-archive", True)
    select("#day", q("#day option").nth(1).inner_text())
    expect(q("#scan")).to_be_enabled()
    select("#source", "kite")
    click("#scan")
    check("#note", "Zerodha is offline")
    expect(q("#desk")).to_be_hidden()

    # A designated fixture exercises the read-only polling control without a broker.
    last = saved["frames"][12]
    fake = dict(saved, frames=saved["frames"][:13], age=20, live=dict(
        observed="2026-12-18T10:20:20+05:30", spot=last["close"], chain=last["chain"]
    ))
    p.route("**/api/structure/kite", lambda route: route.fulfill(json=fake))
    click("#scan")
    check("#stamp", "Kite")
    log("verified", "Kite watch input", "Synthetic quote fixture")
    click("#watch")
    check("#sync", "Sound on")
    assert p.evaluate("window.tones") == []

    def poll_fixture(index, age):
        b = saved["frames"][index]
        fake.update(frames=saved["frames"][:index + 1], age=age)
        fake["live"].update(observed="2026-12-18T" + b["time"] + ":20+05:30",
                            spot=b["close"], chain=b["chain"])
        with p.expect_response("**/api/structure/kite") as response:
            p.clock.fast_forward(20100)
        assert response.value.ok
        expect(q("#scan")).to_be_enabled()
        check("#clock", b["time"])
        tones = p.evaluate("window.tones")
        log("verified", "Fixture tones at " + b["time"], tones)
        return tones

    assert poll_fixture(15, 20) == [390]
    assert poll_fixture(15, 40) == [390]
    assert poll_fixture(16, 20) == [390, 680]
    assert poll_fixture(29, 75) == [390, 680]
    click("#watch")
    check("#watch", "Watch with sound")
    click("#method summary")
    check("#method", "three bars")
    select("#source", "sample")
    check("#note", "Generated example")
    click("#plot .desk-price")
    assert int(q("#seek").input_value()) < 71
    click("#end")


@test
def flow():
    goto("/backtest", "a[href='/flow']")
    click("a[href='/flow']")
    check("#overview", "17,030")
    check("#status", "computer")
    check("#quality", "450 of 450")
    snap("flow-demo", True)
    widths()
    p.set_viewport_size(dict(width=390, height=900))
    snap("flow-mobile")
    p.set_viewport_size(dict(width=1366, height=950))
    click("#heatmap")
    check("#legend", "Bid / Ask")
    select("#bucket", "10")
    select("#step", "10")
    snap("flow-liquidity")
    click("#delta")
    select("#bucket", "300")
    check("#legend", "Cumulative")
    expect(q("#matrix .delta-chart")).to_be_visible()
    snap("flow-delta")
    click("#footprint")
    check("#legend", "Sell / Buy")
    for factor in ["5", "2", "3"]:
        select("#factor", factor)
        check("#overview")
    for kind in ["book", "quote", "trade", "all"]:
        select("#filter", kind)
        check("#log", "No matching" if kind == "quote" else kind if kind != "all" else "Time IST")
    click("#back")
    check("#quality", "449 of 450")
    click("#forward")
    click("#play")
    check("#play", "Pause")
    p.wait_for_timeout(900)
    click("#play")
    check("#play", "Play")
    assert 1 < int(q("#cursor").input_value()) < 450
    q("#cursor").press("Home")
    check("#quality", "1 of 450")
    click("#latest")
    check("#quality", "450 of 450")
    click("details summary")
    check("details", "absorption")
    rows = dl("#csvTape")
    assert len(rows) == 451 and rows[1][1] == "demo"
    with p.expect_download() as d:
        click("#saveTape")
    raw = d.value.path().read_bytes()
    assert len(json.loads(raw)["events"]) == 450
    log("download", d.value.suggested_filename, "450 events")
    for content in [b"{}", raw]:
        with p.expect_file_chooser() as fc:
            click("#openFile")
        fc.value.set_files(dict(name="ticks.json", mimeType="application/json", buffer=content))
        if content == raw:
            check("#title", "Imported replay")
            check("#overview", "17,030")
        else:
            check("#error", "Choose a Strata")
    click("#refresh")
    select("#venue", "kite")
    click("#start")
    check("#error", "Zerodha is offline")
    select("#venue", "mt5")
    select("#symbol", "EURUSD")
    fill("#suffix", ".pro")
    click("#start")
    check("#error", "Vantage is offline")
    snap("flow-offline")


@test
def live_tape():
    goto("/flow", "#matrix table")
    select("#venue", "kraken")
    select("#symbol", "BTC/USD")
    click("#start")
    expect(q("#status")).to_contain_text("Receiving", timeout=45000)
    check("#status", "Receiving")
    check("#title", "Kraken spot")
    check("#quality", "of")
    check("#overview", "Point of control")
    expect(q("#bookNote")).to_contain_text(re.compile(r"· [2-9]\d* books"),timeout=45000)
    check("#bookNote", "Spread")
    check("#quality")
    check("#overview")
    snap("kraken-tape", True)
    key = q("#library").input_value()
    p.reload()
    check("#status", "Recording")
    assert q("#library").input_value() == key
    click("#stop")
    check("#status", "Stopped")
    p.reload()
    check("#status", "Stopped")
    select("#library", key)
    check("#title", "Kraken spot")
    check("#quality", "REPLAY")
    check("#overview", "Point of control")
    snap("kraken-stopped")


@test
def tape_fixture():
    goto("/flow", "#matrix table")
    check("#status", "Synthetic replay fixture")
    select("#library", "1")
    check("#quality", "2501–2600 of 2600")
    check("#title", "FIXTURE")
    click("#older")
    check("#quality", "1–2500 of 2600")
    expect(q("#older")).to_be_disabled()
    click("#newer")
    check("#quality", "2501–2600 of 2600")
    click("#delta")
    check("#matrix", "Classified trades are required")
    click("#heatmap")
    check("#legend", "Bid / Ask")
    check("#overview")
    snap("fixture-depth")
    rows = dl("#greeks")
    assert len(rows) == 5 and rows[1][7] == "1000" and rows[3][7] == "1001"
    assert float(rows[1][9]) > 0 > float(rows[2][9])
    log("verified", "Fixture call Greeks", rows[1])
    with p.expect_download() as d:
        click("#chain")
    raw = d.value.path().read_bytes()
    bars = json.loads(raw)["frames"]
    assert len(bars) == 3 and "chain" not in bars[0] and bars[2]["chain"][0]["call"]["oi"] == 1001
    log("download", d.value.suggested_filename, "3 bars, 2 matched pre-close snapshots")
    click("nav a[href='/structure']")
    select("#source", "file")
    q("#file").set_input_files(dict(name="session.json", mimeType="application/json", buffer=raw))
    check("#note", "Imported replay")
    check("#clock", "09:30")
    check("#desk", "25,650")
    snap("fixture-import", True)


if __name__ == "__main__":
    main()
