# Strata browser runs · 20 December 2026

[Paper replay recording, 23 seconds](replay.mp4) · [Broker ledger recording, 12 seconds](ledger.mp4) · [Full test output](tests.txt) · [Initial failures](failed-attempts.csv) · [Packaged demo](zip-demo.txt)

The MP4 files are Chromium captures. Use **Download raw file** if GitHub shows a file page. Each CSV below records controls and the observed output in order. Across the 14 passing runs, 5,488 rows record clicks, including repeat actions, next-page controls and individual gold rankings. The scripts also change inputs, hover charts, use file choosers, parse exports and check widths from 320 to 1,366 pixels. Counts are actions, not unique controls.

## Paper replay on 17 December 2026

| Example | Entry IST | Simulated entry | Exit IST | Simulated exit | Net result |
|---|---|---:|---|---:|---:|
| NIFTY EMA · 65 units · 25,550 CE | 10:20 buy | ₹181.60 | 15:15 scheduled | ₹215.85 | +₹2,146.79 |
| Gold Donchian · 0.01 lot | 10:30 sell | $3,676.14035 | 13:10 stop bar | $3,687.53749 | −$11.40 |
| EUR/USD EMA · 0.1 lot | 10:20 sell | 1.06816 | 15:15 scheduled | 1.07100 | −$28.40 |

The NIFTY position made ₹2,226.25 before ₹79.46 in simulated fees. The Quant Lab one-day test and the paper engine matched. The gold and FX examples use the assumed contract multiplier in the form. Stops are attributed to a five-minute bar. None of these simulated prices establishes a fill in a live account.

![NIFTY session at the scheduled exit](monitor-time-exit.jpg)

[Entry](monitor-entry.jpg) · [Mobile replay](monitor-mobile.jpg) · [Gold stop](replay-XAUUSD.jpg) · [EUR/USD time exit](replay-EURUSD.jpg) · [All replay actions and outputs](monitor.csv)

A separate pass reloaded a position and closed it manually at ₹181.40. The Quant Lab transfer and file import both opened the RSI and Bollinger plan. It bought the 25,600 put at ₹128.45 and the completed replay stopped at ₹102.70.

![Imported plan and its entry](import-plan.jpg)

## Ledger and monitor

The [running paper CLI](heartbeat.csv) refreshed on screen with a ₹1,000 loss limit, maximum quantity 65 and zero open positions. It used an empty local quote fixture. The [stale ledger test](ledger.csv) used demo trades, an open position, a simulated pending order and an old heartbeat. Switching to the live view showed an empty ledger. No credentials were used. There were no broker orders.

![Paper monitor heartbeat](heartbeat.jpg)

![Stale monitor and order history](ledger.jpg)

## Click logs and screenshots

| Workflow | Observed outputs | Screen |
|---|---|---|
| [Backtester](backtest.csv) | 4 trades, 8 order events, 29 summary rows, 12 comparison rows | [NIFTY](nifty.jpg) · [Comparison](compare.jpg) · [Mobile](mobile-backtester.jpg) |
| [CSV imports](imports.csv) | NIFTY options, crypto prints and depth examples, plus Quant Lab handoff | [NIFTY](nifty.jpg) |
| [Public providers](public.csv) | 249 RELIANCE bars, 365 BTCUSDT bars, 257 EURUSD bars | Daily history |
| [Quant Lab](quant.csv) | 234 priced, 12 excluded by default. Three walk-forward rows exported with the common-date test | [Desktop](quant-lab.jpg) · [Mobile](mobile-quant.jpg) |
| [All 246 signals](signals.csv) | Each default date opened and matched its modal, including missing-price entries | [Signal log](quant-lab.jpg) |
| [Five-minute study](study.csv) | 200 instrument and rule combinations, 126 FX comparisons | [Study](five-minute-study.jpg) |
| [Gold study](gold.csv) · [3,820 rankings](rankings.csv) | Every ranked button matched its name, rank and P&L. The first and final results were +$1,234.01 and −$1,458.36 | [Study](gold-study.jpg) · [Last page](gold-last.jpg) |
| [Guide](guide.csv) | Filters, expandable ideas and a 20-row CSV | [Guide](research-guide.jpg) |
| [Kraken](kraken.csv) | 96 rows opened. 95 mark-priced trades. The first-trade model had 41 trades and 54 unpriced signals. Refresh verified one session | [Replay](kraken.jpg) |
| [Navigation and ZIP](navigation.csv) | 97 files. Extracted code ran both demo trades. [Exact output](zip-demo.txt) | [Replay](monitor-entry.jpg) |

## Failure record and scope

[Initial failed assertions and provider responses](failed-attempts.csv) are kept alongside the passing runs. The first launch omitted the network proxy and trust configuration. Public market and Kraken checks passed when the server was relaunched with that configuration. Browser checks now track unique gold row IDs when ranks tie, handle an already-open guide item, allow the intended profit-factor explanation, and read the floating value separately from its label. Longer waits and serial runs addressed browser timeouts. The two empty assertion messages refer to the guide and tied ranks.

The original research checks ran on the reviewed Phase 3 and 4 code, now [on main](https://github.com/Dragneel0069/strata-trading/commit/37d192809f822c39687f26b308f1dea8cb7d31ae). Replay, ledger, heartbeat, signal drill-down, navigation and the final Kraken pass ran during [Phase 5 and 6 development](https://github.com/Dragneel0069/strata-trading/commit/02e33e61d05a73f9a576f37d489e89c7fc18f511). See [reproduction steps](https://github.com/Dragneel0069/strata-trading/blob/02e33e61d05a73f9a576f37d489e89c7fc18f511/qa/README.md). The offline suite ran with external network calls blocked and MetaTrader 5 unavailable. Its [output](tests.txt) masks the temporary folder name.

The runs exercise the available actions on the listed fixtures. They do not enumerate arbitrary parameter combinations, broker-only states or every generated row after changing inputs. No funded accounts, Windows terminal, live order routing or real broker-feed forward results were tested. Screenshots include example prices and historical or simulated results. They are not performance forecasts.
