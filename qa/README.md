# Browser acceptance tests

Use a fresh local copy with no broker credentials, no private data or existing ledger and no running trading service. Use the project environment from the README. Browser testing is optional and separate from the app dependencies. The scripts use Chromium and the Playwright Python package.

```sh
python -m pip install playwright
python -m playwright install chromium
python app.py --port 3784
```

In a second terminal run the following command from the project root. Set `CHROMIUM` if you prefer an installed executable. The script uses `/usr/bin/chromium` when available and otherwise uses the Playwright build.

```sh
python qa/customer.py --root http://127.0.0.1:3784 --out browser-evidence
```

The default run checks the disconnected app. Pass one or more group names to narrow it down. The available groups are `backtest imports public quant signals kraken study gold guide rankings monitor navigation` and the separate `ledger` and `heartbeat` scenarios below. The rankings group clicks every gold ranking row, including tied ranks. The signals group checks all 246 default Quant Lab log entries. These tests can take several minutes. The public feeds and Kraken refresh require network access. Network or data-provider errors count as failures. Only the packaged archive results use fixed historical expectations.

The script uses new browser storage for each group. It clicks controls, opens dialogs, imports the example files, validates downloads and checks selected viewport widths. It saves a CSV of actions and outputs per group, screenshots, and any error state. Add `--record` to save WebM captures. Use a fresh output folder for each rerun to retain failures. Review the captures before sharing.

## Read-only ledger scenario

Start a second server with a new test ledger. The fixture refuses to overwrite a file. It creates demo paper fills, one open position, a simulated pending order and a stale heartbeat. Do not use this ledger for actual trading.

```sh
python -m qa.fixture data/qa-paper.sqlite3
python app.py --port 3787 --monitor-db data/qa-paper.sqlite3
```

From a different terminal run the ledger check.

```sh
python qa/customer.py --root http://127.0.0.1:3787 --out browser-evidence --record ledger
```

A Live view with no records is expected. The browser has no route for placing orders. These checks do not establish that a live broker, credentials, the Windows terminal, a funded account or real-time trading will operate correctly.

## Continuous paper monitor

Use a fresh database and an empty JSON file containing `{}` named `quotes.json`. Run each line in its own terminal. There are no positions or entry plan. The check verifies that automatic refresh sees an active paper process and reports the configured limits.

```sh
python -m execution.cli --db data/heartbeat.sqlite3 monitor --broker zerodha --paper-quotes quotes.json --max-qty 65 --max-daily-loss 1000 --interval 2
python app.py --port 3790 --monitor-db data/heartbeat.sqlite3
python qa/customer.py --root http://127.0.0.1:3790 --out browser-evidence heartbeat
```

Stop the two processes with Ctrl+C when done.
