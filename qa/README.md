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

The default run checks the disconnected app. Pass one or more group names to narrow it down. The available groups are `backtest technical pagination imports public quant signals structure flow live_tape optimizer portfolio walk risk grids kraken study gold guide rankings monitor recovery navigation chart_controls live_chart_fixture` and the separate `ledger` and `heartbeat` scenarios below. The rankings group clicks every gold ranking row, including tied ranks. The signals group checks all 246 default Quant Lab log entries. These tests can take several minutes. The public feeds and Kraken refresh require network access. Network or data-provider errors count as failures. Only the packaged archive results use fixed historical expectations.

Run `node --experimental-default-type=module qa/structure.mjs` with Node 22 to check the desk calculations, including every prefix of the generated session. Run `python qa/customer.py --out browser-evidence --record structure` against the disconnected local server for the desk control checks. The watch test intercepts the Kite response inside Chromium using a labeled fixture. It does not contact a broker.

The `optimizer` and `portfolio` groups exercise both research views, verify that downloaded ledgers reproduce displayed results, and test saved strategy cutoffs, invalid grids, weights, chart controls, halts and mobile layouts. The `grids` group runs each of the 20 single-signal presets against XAU/USD with the default nine combinations. The `walk` group reconciles each test window against its fills, checks rolling and expanding selection and verifies the ranking and exclusion exports. The `risk` group checks the fan chart on desktop and mobile, drawdown frequencies, reproducibility, invalid block sizes, reset and a sample cut short by a halt.

```sh
python qa/customer.py --root http://127.0.0.1:3784 --out validation-evidence --record walk risk
```

The script uses new browser storage for each group. It clicks controls, opens dialogs, imports the example files, validates downloads and checks selected viewport widths. It saves a CSV of actions and outputs per group, screenshots, and any error state. Add `--record` to save WebM captures. Use a fresh output folder for each rerun to retain failures. Review the captures before sharing.

## Order flow checks

Run `node --experimental-default-type=module qa/tape.mjs` on Node 22 or `node qa/tape.mjs` on Node 24. Run `python qa/customer.py --record flow live_tape` on the disposable app above to test imports, playback, responsive layouts, offline brokers and public Kraken capture across a page reload. The second test requires at least two public depth responses. Stop the disposable server if interrupted.

For the additional `tape_fixture` group, run `python -m qa.flow_fixture` in another terminal and use the following command. This separate server seeds a temporary database with 2,600 synthetic depth events and three synthetic option snapshots. It exercises pagination, Greeks export and importing the recording into the F&O desk. Stop it with Ctrl+C.

```sh
python qa/customer.py --root http://127.0.0.1:3844 --out browser-evidence --record tape_fixture
```

## Live Charts and the technical chart

The default `technical` group exercises chart styles, all four indicators, range selection, zoom and a CSV with no index opens. The separate `live` group needs a synthetic provider. Start `python -m qa.live_fixture` in another terminal and run the following command.

```sh
python qa/customer.py --root http://127.0.0.1:3845 --out browser-evidence live
```

The fixture supplies historical quotes to the live chart endpoints. The browser cycles through all instruments, timeframes, capital presets and strategies. It also checks recovery from a failed quote request and switching instruments during a backtest. Stop the fixture after the test.

## Audit button coverage

After collecting the passing default, live, tape_fixture, ledger and heartbeat runs, cross-check the static HTML controls against the recorded clicks. Supply all output directories to the command if you split the runs. Choose one passing CSV per group.

```sh
python qa/button_coverage.py browser-evidence --out browser-evidence/buttons.csv
```

The audit reports the source line, selector, observed label, click log and CSV record for each button on all eleven pages. Generated controls are verified in the workflows themselves. For example, `pagination` generates enough trades to enable both arrows, and `recovery` selects each generated drill step.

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


## Recovery drill and risk alerts

The `recovery` group clicks all six stage buttons, moves in both directions, restarts the walkthrough and checks the 128.8% loss reading. It verifies the recovery dialog, filters, desktop and phone layouts, and saves the four drill CSV downloads. The `ledger` and `heartbeat` groups cover a stale monitor and a running CLI with separate fixtures.

```sh
python qa/customer.py --root http://127.0.0.1:3784 --out browser-evidence --record recovery
python -m unittest discover -s tests -v
```

For a manual outage check, run `python -m execution.cli --db data/heartbeat.sqlite3 alerts --broker zerodha --watch` in another terminal alongside the disposable continuous paper monitor above. Stop only that test monitor. Wait for a Stopped record, restart it against the same database and confirm the next Healthy record. No entry plan is loaded, so Review remains visible.

## Wickline

Run the adapter checks with Node 24 or Node 22 with `--experimental-default-type=module`. Start the local simulated market fixture in the project environment, then run the Chromium check in another terminal.

```sh
node qa/wickline.mjs
python -m qa.live_fixture
```

```sh
python qa/wickline.py browser-evidence
```

The browser check uses the loopback fixture on port 3845, blocks external browser quotes, and checks a NIFTY run, marker visibility at the replay cursor, MACD, a local indicator script, both return links, the market list, search, every Strata symbol and narrow screens. The quotes are synthetic. Stop the fixture with Ctrl+C.

## Alpha Engine

Run the engine tests with the project Python environment. For Chromium use a fresh local Strata instance, with no broker credentials, listening on port 3845. Stop any fixture using that port first.

```sh
python -m unittest discover -s tests -p test_alpha.py -v
python app.py --port 3845
```

In a second terminal run `python qa/alpha.py browser-evidence`. The test covers default discovery, settings, JSON and CSV exports, paper entries, date overlap, forward replay, FX risk variants, mobile widths and the Quant Lab handoff.
