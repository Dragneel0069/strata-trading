# Broker readiness and recovery · 20 December 2026

[Watch the recovery drill](recovery78.mp4) · [Watch the broker ledger](ledger78.mp4) · [108 button checks](buttons.csv) · [154 automated tests](automated-tests.txt) · [Source ZIP test](zip-verified.txt)

The two MP4s are Chromium recordings. Use **Download raw file** on GitHub to play locally. All trading activity shown here uses paper fixtures or historical replays.

## What a loss halt looks like

| Drill clock (IST) | Observation | Actual output |
|---|---|---|
| 10:20:00 | Paper entry | 65 NIFTY 25,550 CE at ₹181.60. Entry fees ₹28.92. |
| 10:20:05 | [Quote lost](quote-expired.jpg) | Floating P&L unavailable. Entry checks blocked. |
| 10:20:40 | No successful poll for 35 seconds | Stale. One position remains open. |
| 10:20:41 | [Reopened the same paper ledger](recovered.jpg) | Floating −₹851.50. Including fees, −₹880.42 with ₹119.58 left. |
| 10:20:46 | Loss limit reached | Sold 65 units at ₹162.90. Gross −₹1,215.50, fees ₹72.85, net −₹1,288.35. |
| 10:20:51 | [Second entry rejected](halt.jpg) | Flat, zero pending, halt retained. The loss used 128.8% of the ₹1,000 budget. |

Direct browser downloads include the [orders](drill-6-dry_run-orders.csv), [daily result](drill-6-dry_run-daily.csv), [risk checks](drill-6-checks.csv), and [monitor history](drill-6-history.csv). Order creation times reflect when the test wrote the ledger. The scenario clock and trade date are 17 December 2026.

![Completed drill with risk readings, timeline and simulated fills](halt.jpg)

The [first capture](before-percent.jpg) capped the numeric loss label at 100%. The [rerun](recovery.csv) verifies 128.8% while the progress bar stays bounded. [Mobile layout](halt-mobile.jpg) · [Recovery checklist](checklist.jpg)

## Independent alert watcher

The execution CLI ran in paper mode with an empty local quote fixture and no automated entry plan. The observer ran in another process reading the same ledger. [Raw JSON lines](alerts.jsonl)

| UTC | Monitor | Checks |
|---|---|---|
| 15:29:45 | Healthy | Review. No entry plan. |
| 15:30:07 | Stopped | Blocked. The operator stopped the test monitor. |
| 15:30:25 | Healthy | Review. The monitor came back and the entry plan warning remained. |

[Zerodha paper preflight](zerodha-preflight.json) and [Vantage live-ledger preflight](vantage-preflight.json) both returned **Blocked**, exit code 1. Zerodha was missing the API key and access token. MT5 was disabled without a pinned login or server. The checks used clean environments without broker secrets. Account enquiries were tested with simulated adapters. No real terminal, funded order, cancellation or broker connection was exercised.

## Click records

The [button audit](buttons.csv) matches each static HTML button to the exact click log and CSV record. The 16 passing browser groups contain **5,534 recorded clicks** including repeated controls, navigation and dynamically generated rows. All seven HTML pages are covered. The tests do not enumerate all parameter combinations or account-dependent states.

| Page | Static buttons | Action logs | Captures |
|---|---:|---|---|
| Backtester | 23 | [Run and compare](backtest.csv), [uploads](imports.csv), [public feeds](public.csv), [pagination](pagination.csv) | [NIFTY](nifty.jpg), [comparison](compare.jpg), [phone](mobile-backtester.jpg), [last orders](last-events.jpg), [last trades](last-trades.jpg) |
| Quant Lab | 19 | [Controls](quant.csv), [246 signal entries](signals.csv) | [Desktop](quant-lab.jpg), [phone](mobile-quant.jpg) |
| Kraken | 20 | [96 sessions and refresh](kraken.csv) | [Replay](kraken.jpg) |
| Five-minute study | 7 | [200 strategy rows and 126 FX comparisons](study.csv) | [Study](five-minute-study.jpg) |
| Gold | 5 | [Study](gold.csv), [all 3,820 ranking selections](rankings.csv) | [Results](gold-study.jpg), [last page](gold-last.jpg) |
| Guide | 9 | [Filters and ideas](guide.csv) | [Guide](research-guide.jpg) |
| Monitor | 25 | [Replay](monitor.csv), [recovery](recovery.csv), [ledger](ledger.csv), [heartbeat](heartbeat.csv), [navigation and download](navigation.csv) | [Scheduled exit](monitor-time-exit.jpg), [plan import](import-plan.jpg), [stale ledger](ledger.jpg), [running monitor](heartbeat.jpg) |

The existing research pages were tested on [merged PR #3](https://github.com/Dragneel0069/strata-trading/commit/0b366b7c55e51ed89c1d26f1e4c591f7d5b35b74). The monitor, drills, additional pagination and download checks were run during [Phase 7 and 8 development](https://github.com/Dragneel0069/strata-trading/commit/efc6e822ccb0931a222b2977a215b46101060024). The full offline suite ran with network access disabled and MT5 unavailable. Its log replaces the random temporary directory name. The 101-file ZIP was extracted and validated in a clean directory. [Reproduction steps](https://github.com/Dragneel0069/strata-trading/blob/efc6e822ccb0931a222b2977a215b46101060024/qa/README.md)
