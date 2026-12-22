"""Match each static HTML button to a click in a passing Chromium run."""

import argparse
import csv
from html.parser import HTMLParser
from pathlib import Path

GROUPS = {
    "index.html": ("backtest", "technical", "imports", "public", "pagination"),
    "live.html": ("live",),
    "kraken.html": ("kraken",),
    "monitor.html": ("monitor", "recovery", "ledger", "heartbeat"),
    "research.html": ("optimizer", "portfolio", "walk", "risk"),
    "flow.html": ("flow", "live_tape", "tape_fixture"),
    "structure.html": ("structure",),
    "quant.html": ("quant", "signals"),
    "intraday/report.html": ("study",),
    "intraday/xauusd.html": ("gold", "rankings"),
    "strategy-guide.html": ("guide",),
}


class Buttons(HTMLParser):
    def __init__(self):
        super().__init__()
        self.buttons = []
        self.button = None

    def handle_starttag(self, tag, attrs):
        if tag == "button":
            self.button = [self.getpos()[0], dict(attrs), ""]

    def handle_data(self, s):
        if self.button is not None:
            self.button[2] += s

    def handle_endtag(self, tag):
        if tag == "button" and self.button:
            self.buttons.append(self.button)
            self.button = None


def controls(page):
    parser = Buttons()
    parser.feed((Path(__file__).resolve().parents[1] / "web" / page).read_text(encoding="utf8"))
    for line, attrs, label in parser.buttons:
        text = " ".join(label.split())
        match = None
        if "id" in attrs:
            selector = "#" + attrs["id"]
        elif attrs.get("class") == "filter":
            selector = ".filter"
            match = text
        elif "data-close" in attrs:
            selector = (
                "#setup" if attrs["aria-label"] == "Close setup" else "#method"
            ) + " [data-close]"
        else:
            field = next(key for key in attrs if key.startswith("data-"))
            selector = f"[{field}={attrs[field]}]"
            if attrs.get("data-open") == "help":
                selector = ("header " if attrs.get("aria-label") else "footer ") + selector
            if attrs.get("data-open") == "csvHelp":
                selector = "#setup " + selector
        yield line, selector, match


def report(folders, destination):
    logs = {}
    missing = []
    for path in folders:
        for group in {g for groups in GROUPS.values() for g in groups}:
            source = path / (group + ".csv")
            if source.is_file():
                with source.open(encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                if rows[-1][:2] != ["PASS", group]:
                    raise ValueError(f"{source} did not pass.")
                if group in logs:
                    raise ValueError(f"Multiple runs for {group}. Choose one.")
                logs[group] = rows
    count = 0
    with destination.open("w", newline="", encoding="utf8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "HTML page",
                "Source line",
                "Selector",
                "Observed label",
                "Click log",
                "CSV record",
                "Result",
            ]
        )
        for page, groups in GROUPS.items():
            for line, selector, match in controls(page):
                found = next(
                    (
                        (label, g + ".csv", number)
                        for g in groups
                        for number, (action, target, label) in enumerate(logs.get(g, []), 1)
                        if action == "click"
                        and target.replace('"', "") == selector
                        and (not match or label == match)
                    ),
                    None,
                )
                if not found:
                    missing.append((page, line, selector, match))
                writer.writerow(
                    [page, line, selector, *(found or ("", "", "")), "PASS" if found else "MISSING"]
                )
                count += 1
    if missing:
        raise SystemExit(f"Unmatched controls: {missing}")
    print(f"Verified {count} static buttons across {len(GROUPS)} pages.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report(args.folders, args.out)
