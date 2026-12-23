# Strata

A local Python web app for strategy research and simulated trading on intraday NIFTY 50 options, NSE cash equities, spot gold, forex and crypto. **The web app simulates trades and can display a local execution ledger in read-only mode.** The separate execution CLI can place real orders on Zerodha and Vantage MT5 when explicitly enabled. It defaults to paper trading.

Read [Automation, monitoring and recovery](AUTOMATION.md) before using the CLI. The browser and the monitor run independently. Starting the web app does not start a trading service.

## Quick start

Use a 64-bit Python 3.12 installation. NautilusTrader uses a large binary wheel. The first install may take a few minutes.

### Windows PowerShell

Open a terminal in the extracted Strata folder. For Vantage, use a Windows machine with the MetaTrader 5 terminal installed.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-mt5.txt
.\.venv\Scripts\python.exe app.py
```

### Linux or macOS

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

Open [Backtester](http://127.0.0.1:3000/backtest). The **5-minute study** tab opens a separate historical report covering 19 December 2025 through 18 December 2026. Select **Download study** for the five-minute inputs, trade ledger, source manifest and Python replay. The report uses first-signal entries and a 15:15 IST exit. The interactive backtester uses the parameters shown on its own configuration form.

Keep the local server bound to 127.0.0.1. This is a single-user application without an account login. Keep credentials on your own machine and out of chat, source files, logs and downloads. Press Ctrl+C to stop the server.

## Wickline charts

Start Strata as above and open [Wickline](http://127.0.0.1:3000/wickline/). Strata serves the bundled Wickline browser app from the same Python process. No Node install or separate Wickline account is required.

- **Live charts** opens the selected symbol and interval in Wickline via **Wickline ↗**. Use the Strata market picker, search for a symbol with the Strata badge, or choose **Markets → Strata markets** in the sidebar. The sidebar compares the latest daily close with the previous one. The active market chart requests fresh data every 15 seconds, or every two seconds for Kraken Spot. Quotes can be delayed or from the last session.
- **Backtester → Performance → Open in Wickline** opens the candles and simulated fills from that run. For NIFTY options the candles show the index. Arrows show buys and sells, with CE or PE labels. Hover over a candle for strike and fill price. Use **Replay** to step through without seeing future fills. **Backtester** returns to that run.
- A run keeps its original interval. Tick data and incomplete index OHLC cannot be charted this way. Runs stay in the same browser workspace for up to eight recent results and expire after two hours of inactivity or a server restart. Reopen a run from Backtester if a saved link expires.
- Strata live charts support 5m, 15m, 1h and daily data, plus 1m for crypto. Wickline builds other compatible intervals from the available history. **Live charts** returns to the underlying Strata interval. Intraday Strata market labels use IST for NSE and crypto, UTC for FX and gold. Frozen runs use the original backtest clock.

Wickline saves chart layouts, scripts and practice accounts in the browser. Its paper orders and script tests are separate from Strata's simulation ledger and execution CLI. This integration places no broker orders. Wickline's other venues may contact external services. Some require a Twelve Data key or a separately configured Wickline server. Those services and the Electron desktop app are outside the bundled static build. See [Wickline upstream](https://github.com/keptaduona/wickline) and [source details](LICENSES/Wickline-source.txt).

## Market recording and order flow

Open **Order flow** from Backtester or the F&O desk, or visit [the local recorder](http://127.0.0.1:3000/flow). It opens a labeled synthetic demo unless recording is active. Choose a feed and press **Start recording**. Closing a tab keeps recording on the local server. Press **Stop** before shutting down to end capture cleanly. Recording is read-only and independent of the execution CLI.

| Feed | Captured data | Setup and limitations |
| --- | --- | --- |
| Kraken spot | Recent classified trades, then incremental trades with ID deduplication and ten levels per side | Public BTC/USD, ETH/USD and SOL/USD. Polls about every six seconds. Depth times reflect receipt. This is sampled depth. Queue position and all intermediate book changes are unavailable. |
| Zerodha Kite | Front NIFTY futures full-mode WebSocket packets, five levels per side, last price, volume and OI. Separately samples the nearest option expiry and up to 21 strikes about every 20 seconds. | Use the existing local Kite credentials and market data access. Contracts resolve from the daily NFO dump. Start weekdays 09:15–15:15 IST. Recording ends around 15:20. Chain sampling requires a published five-minute candle from 09:20. Futures quotes have no aggressor direction. |
| Vantage MT5 | Bid and ask ticks. Last trades require the last-price flag and positive real volume. Direction requires an explicit buy or sell flag. | Enable MT5 on Windows, sign in to Vantage, show the symbol in Market Watch and enter the broker suffix if needed. Many CFDs supply quotes only. |

One local server process supports one active recording. The latest 200 recordings appear in the selector. Data stays in `data/market-recordings.sqlite3` on the server and is excluded from the app ZIP. Monitor disk usage. There is no automatic deletion. The app reconnects after feed errors while running. A restarted server requires a new recording. Gaps longer than 60 seconds can also mean a quiet market. A reconnect cannot restore missed quote updates.

### Phase 13 · Captures and option history

Choose a saved recording, then **Older** or **Newer** for consecutive windows of up to 2,500 events. Save replay preserves full event data through the current slider position in JSON. CSV exports a flat summary with UTC timestamps and best prices. Playback advances one event per step. Use **Latest** to resume following the feed.

**F&O replay JSON** and **Greeks CSV** cover the whole captured session through its latest available completed candle. Import the JSON into the F&O desk. Each candle uses only the last matching chain observed in the minute before the close. Missing snapshots remain missing. If capture ends before the next completed candle arrives, its chain will be absent. Greeks are Black–Scholes estimates using the index close, option midpoint, 6% continuous rate and zero dividends. IV is a fraction, theta is per calendar day and vega is per volatility point. Unsolvable IVs leave the corresponding Greeks blank.

### Phase 14 · Reading the tape

Switch among the trade footprint, liquidity heatmap and cumulative volume delta. The heatmap keeps the latest visible size in each time bucket. The profile and 70% value area use executed volume, including unknown sides. Delta excludes unknown direction. Quote-only feeds display unavailable metrics as dashes. The matrix shows the last 24 occupied buckets and up to 60 price levels. All statistics reset at each window boundary.

Large prints compare size with the prior 20 trades. A stalled-pressure alert requires at least five classified trades, a net imbalance of at least 70% and no price progress in that direction. Sweeps require a break and close back through the prior three consecutive buckets' high or low. Only closed buckets qualify. These are descriptive heuristics. They cannot identify a trader or confirm institutional intent.


## NIFTY F&O desk

Open [F&O desk](http://127.0.0.1:3000/structure) or `/signals`. The browser has no order actions on this screen. Its model is independent of the automation CLI and the Quant Lab portfolio. Reference quotes are observations. They are not simulated fills or an estimate of realized profit.

- **Generated demo** uses a deterministic synthetic session to demonstrate every panel. Select an event time to replay up to that close. **Latest** returns to the final candle. Save replay exports the visible prefix as JSON. Signals CSV exports entries and exits through that time.
- **NIFTY archive** replays real five-minute index candles in the packaged study. The archive does not contain matching historical option chains, futures tape or implied volatility snapshots. Absent fields display a dash. The nearest 50-point strike is indicative.
- **Zerodha Kite** uses the existing local Kite credentials and market data entitlement. Select Refresh, then Watch with sound to poll every 20 seconds. It reads recent quotes on up to 21 paired strikes from the nearest listed expiry, India VIX and the nearest futures contract. Quotes older than 45 seconds are excluded. No credential is entered in this page. Never upload a session containing credentials.
- **Import replay** expects one JSON object with day (YYYY-MM-DD), expiry, lot and frames. Export the demo as a working example. A session starts with the bar closing at 09:20 IST, advances every five minutes without gaps and ends no later than 15:15. A partial prefix is valid. Session data stays in browser memory until reloaded or saved.

Each frame requires `time` (HH:MM close IST), `open`, `high`, `low` and `close`. Optional fields include numeric `vix`, `future` with price, oi and optional bidSize/askSize, and `prints` with price, size and side (buy, sell or unknown). A `chain` array contains strike, call and put objects. Each leg needs oi in **underlying units** and may include bid, ask, price, volume and annualized iv as a decimal. Convert lots to units before import. Use the same expiry throughout. Only include information available by each bar close.

Optional replay context can be attached to a frame. Use `sectors: [{"name":"IT","change":1.2}]` for percentage moves from the previous close. Use `flows: {"asOf":"2026-12-17","fii":-100,"dii":75}` for prior-day net cash flows in ₹ crore. Use `news: [{"kind":"calendar","title":"Example release at 11:00","source":"Example calendar"}]` for event announcements or set kind to `news` for headlines. Attach each item only on the first close when it was known. Institutional data and news are replay inputs. The live Kite adapter requests eight sector indices and displays only those with a fresh quote and a previous close.

Live quotes can move between closes. Each poll records a snapshot for the upcoming close only in the minute before that close. Snapshots are never backfilled. The newest live panel can differ from the closed-bar replay. The first alert requires a new event younger than one minute. Browser suspension can delay or suppress alerts. A stale or missing feed cannot guarantee an exit.

Signals use completed five-minute bars regardless of chart interval. EMA votes on the 5/13 spread. Structure requires a break of a pivot confirmed three candles later. The combined rule also requires a matching trend and consecutive futures observations with rising OI. Bullish entries buy a call and bearish entries buy a put. An opposite vote or 15:15 exit sells the same simulated contract. A new entry can occur from the next candle. Risk controls for real orders remain in the separate automation process.

PCR, strike walls, max pain, changes in OI and signed gamma refer only to the visible chain window. Read the on-screen calculation guide for the gamma convention, IV solver, uncertainty, chart markers, futures volume profile and data limitations. The rule-based session notes explain displayed values. No external AI service receives market data.

## First run

1. In **Backtester**, choose a market, instrument, source and time period. The initial example uses NIFTY 50 signals to buy calls and puts. It starts with ₹100,000 and a 5/13 EMA rule. These are editable examples.
2. Review **Costs & risk limits**, then click **Run backtest**. Check the dates and data source under **Summary**. The price chart shows buy and sell markers. Click a closed trade for a breakdown and use **Export CSV** to save the selected log.

The private Cloud preview has cached public daily and hourly history for 15 symbols, including 2025. Its crypto hourly series covers 2025. The downloadable code requests public history when needed and omits the preview cache, personal data, broker credentials and local environment. Availability of public data varies by network and location. Select **Generated sample** for a deterministic offline test. Sample data is synthetic and capped at 5,000 rows.

## Live Charts and quick backtests

[Live Charts](http://127.0.0.1:3000/live) shows up to 180 candles. Prices may be delayed. The change is measured from the first displayed close. A forming candle can appear on the chart. **Run on live chart** uses only the completed candles from that snapshot. If another tab replaces the snapshot, refresh the chart before rerunning. A change of instrument, interval, strategy, capital or completed data clears the previous result.

The quick test holds a single long position or cash. It allocates 95% of capital, charges 2 basis points per side (5 for crypto), adds 1 basis point of adverse slippage per fill and halts at a 20% drawdown. The EMA 5/13 rule starts after 13 closes and can first fill at the next open. Remaining positions close at the last completed candle. Index simulations use hypothetical units of the underlying index. The gold feed uses the GC futures price as a proxy. Use the NIFTY Backtester for options premiums and lot sizes.

## Paper replay and monitoring

Open [Monitor](http://127.0.0.1:3000/monitor) and use **Next event** to see the first entry in the example. **Finish** applies the remaining risk checks through the 15:15 IST open. For the 17 December 2026 NIFTY EMA example with one lot and zero assumed spread, the 25,550 call fills at ₹181.60 and closes at ₹215.85. Estimated fees are ₹79.46. The simulated net is ₹2,146.79. Changing the session, lot size or costs changes this result.

To try your own rules, set a stop in Quant Lab, rerun and select **Export paper plan** → **Open in replay**. Review the date, units and spread, then load the session. A downloaded JSON plan works via **Import plan JSON**. Replay stays in memory and never writes to the CLI database.

The **Broker ledger** tab is disconnected by default. For broker-fed paper testing and read-only monitoring, follow [Forward testing and the local dashboard](AUTOMATION.md#forward-testing-and-the-local-dashboard). See the [browser checks](qa/README.md) for reproducible customer workflows, downloads and screenshots.

### Broker readiness, alerts and recovery

Open **Monitor → Recovery drill** to try a lost quote, an expired heartbeat, a restart and a daily loss halt in an isolated paper ledger. Use **Broker ledger → Alerts only** to inspect a connected monitor. Export checks, monitor history and orders independently. The browser remains read-only for broker activity.

The `preflight` command checks local configuration and risk limits. An optional `--probe` reads broker account status. A separate `alerts --watch` process detects outages even when the execution process has stopped. See the [risk checks and recovery runbook](AUTOMATION.md#phase-7--broker-readiness-and-risk-checks).

## Kraken market data and cloud access

In **Live charts**, choose BTC/USD, ETH/USD or SOL/USD under **Kraken spot**. These
are Kraken USD spot instruments. Binance USDT pairs and Kraken gold perpetual
replay are separate markets. A shared server-side connection subscribes to
Kraken's public OHLC WebSocket v2. The browser polls Strata every two seconds.
Strata backfills and caches recent OHLC data via REST. Backtests use only
REST-confirmed candles and exclude Kraken's final uncommitted row.

**LIVE** requires a current WebSocket update for the requested Kraken pair and
interval. **STALE** means the connection has no fresh market update.
**DISCONNECTED** indicates a connection or subscription failure, or a connection
still being established. The last real candles can remain visible, with their
status and source shown. **SIMULATED** identifies generated demo data or simulated
fills. **REPLAY** identifies historical market data being played back. A live
connection failure never loads demo data.

Restricted cloud environments need outbound TCP 443 through the configured proxy
for these hosts. All requests below are public and require no API keys.

| Host | Purpose |
| --- | --- |
| `ws.kraken.com` | HTTPS CONNECT and WebSocket upgrade for `wss://ws.kraken.com/v2` |
| `api.kraken.com` | Spot REST OHLC backfill and order-flow Trades/Depth reads |
| `futures.kraken.com` | Gold perpetual replay refresh using mark and trade candles, executions and funding |
| `query1.finance.yahoo.com` | Existing chart feed for indices, equities, gold and FX |
| `data-api.binance.vision` | Existing Binance crypto charts |

In Codex Cloud environment settings, keep restricted Internet access and existing
presets enabled, add the required hosts to the allowlist, and apply the settings
to the running chat. A CONNECT 403 with no upstream HTTP status means the proxy
denied the tunnel. An upstream HTTP error after CONNECT 200 comes from the
destination or its edge. Keep TLS verification enabled.

From an environment with those routes enabled, run the real API probe against the
running app. It requires a current market update, validated OHLC history and a
successful derivatives funding response.

```bash
python -m qa.kraken_live_probe --app http://127.0.0.1:3000
```

## Kraken replay

Open [Kraken replay](http://127.0.0.1:3000/kraken) to explore the gold perpetual PF_XAUUSD. This instrument follows the Gold 24/7 Pyth Index. Prices can differ from spot XAU/USD and broker quotes. The snapshot works without credentials. The Kraken connector uses only public, read-only data requests.

1. Pick a session date and press **Replay** to see one completed five-minute candle at a time. **Signal** jumps to the deciding candle. **Entry** and **Exit** go to the reference windows. Use the slider, pause, single-step or hover a visible bar to see its taker volume and votes. The x-axis labels are IST bar starts. The final candle starts at 15:15. The daily ledger is hidden during playback.
2. Under **Set up backtest**, choose one to three of the 20 price rules and volume delta. Each uses Quant Lab's default lookbacks. Volume delta measures signed taker volume over five bars with a 5% threshold. There is no historical order book in this replay. The first eligible completed bar with sufficient directional votes wins, with ties skipped. Indicators start fresh every day at 09:15. Enter at the next bar, no later than 15:10, and exit at 15:15 IST. The default Donchian, regression and NR7 example needs two votes. It was previously selected on spot gold, so this is an exploratory backtest.
3. Choose the pricing assumption. **Mark price** uses the mark at the scheduled boundary. It can be untradeable. **First trade** uses Kraken's first execution inside each scheduled five-minute window. The actual time may be later by up to five minutes. If either window contains no trade, the day is left unpriced, with no retry. Missing exits can leave real positions open. Incomplete outcomes can materially bias the sample. Neither mode guarantees available size or models the queue.
4. The default is one ounce, $10,000 starting capital, 5 bp per side in fees and 1 bp per side in adverse slippage. Funding uses the hourly absolute rate, prorated over the holding period, with positive rates charged to longs. No compounding, stop-loss, collateral or liquidation model is included. Maximum drawdown uses session-end balances. Export **Trade log** for the complete range including missing prices.
5. **Refresh data** checks the latest completed days, up to seven per update, through 15:20 IST plus two minutes for publication. It verifies the combined taker volumes against Kraken trade candles and writes the optional local cache separately from the release snapshot. A failed check preserves the previous archive. Incomplete dates are listed beneath the summary.

The packaged data in `data/kraken-xau.json.gz` contains 135 validated sessions including weekends and 41,676 public trade observations aggregated by bar from 6 August through 19 December 2026. The release excludes 30 October owing to an absent hourly funding rate. Each session includes 73 mark candles, first trade references, taker buy and sell totals and funding rates. Source references include [market candles](https://docs.kraken.com/api-reference/candles/market-candles), [executions](https://docs.kraken.com/api-reference/market-history/get-public-execution-events), [historical funding](https://docs.kraken.com/api-reference/historical-funding-rates/historical-funding-rates) and [Kraken Pro fees](https://www.kraken.com/pro/fees).

## Quant Lab

Open [Quant Lab](http://127.0.0.1:3000/quant). It works offline after installation. You can also select **Combine signals in Quant Lab** from a supported NIFTY or forex rule in Backtester. The link copies the market, rule and its parameters. The lab uses its own five-minute archive, dates, sizing, costs and exits.

1. Choose NIFTY options, spot XAU/USD or one of the eight forex pairs and set the date range. The default example combines RSI and Bollinger reversion. Presets are research examples.
2. Select one to three distinct signals. Click the parameter line below each rule to adjust it. The 12 price rules below, narrow-range breakout, ADX pullback and volatility squeeze supply 15 quantitative signals. The five price patterns use sweeps, market structure, gaps and order blocks. These bar patterns cannot measure actual order flow.
3. Choose the number of votes required on the **same completed bar**. A direction must meet the minimum and have more votes than the opposite direction. Neutral votes do not count. Every session starts at 09:15 IST with fresh indicators. The first eligible signal enters at the next open, between 09:20 and 15:10 inclusive. There is at most one entry attempt a day, with a time exit at 15:15 IST. The standard Backtester exit rules below do not apply here.
4. Set optional stop and target percentages and choose the price coverage. Set entry times, costs and the drawdown halt under **Timing, costs & risk**. A positive halt prevents further entries in that simulation after the session balance reaches the drawdown limit. This is a daily check. Losses can exceed the limit. Zero disables it. Fixed sizing can exhaust capital and produce drawdowns above 100%.
5. Select **Run backtest**. The combination and each rule run independently under the same assumptions. Select a chart label or comparison row for that simulation’s statistics and signal log. Open a log row to inspect votes, direction, prices and costs. The comparison CSV includes all results. The log CSV includes the selected simulation and filter, across all pages. **Save setup** stores settings locally in this browser. Use **My strategies** to load a saved setup before rerunning it. Use new date ranges for out-of-sample checks.

### Alpha Engine

Open [Alpha Engine](http://127.0.0.1:3000/alpha) from Backtester, Quant Lab or Strategy research. It uses the same five-minute archive, option contracts, position sizing and modeled trading costs as Quant Lab. No broker connection, external AI service or new dependencies are required.

1. Choose NIFTY, gold or one of the eight FX markets. Set the date range, signal families, rounds, walk-forward windows and final holdout. The timeline counts archived sessions before checking prices. At least 48 sessions are required. A short history may make the minimum test trades impossible. To try **Forward replay**, reserve later dates by ending the experiment early.
2. Set costs and validation thresholds before running the search. The default slippage is 5 bps per side for NIFTY and 1 bp elsewhere. Enter a stop or target as a percentage of the traded price, including the option premium for NIFTY. Combining EMA and channel or RSI and Bollinger adds a candidate requiring simultaneous agreement. The optional entry and exit search also tests a 30-minute later entry window and alternative stop/target pairs from round two. The rule still takes only the first qualifying signal each day.
3. **Run experiment** starts a bounded, deterministic search. The first half of development sessions drives discovery. Each round varies the best three candidates' lookbacks, trying shorter lookbacks on sparse signals and longer ones when costs consumed gross profits. Duplicates are skipped. Training requires at least eight trades on the same available dates across candidates. The ranking score subtracts maximum drawdown from net return in percentage points. Ties favor higher net P&L then the earlier candidate.
4. Before each walk-forward window the engine ranks the pool using only earlier observations. All development data then selects a single finalist. Only that finalist runs on the holdout. **Research loop** traces its lineage. **Inspect in Quant Lab** loads its configuration, training cutoff and holdout dates. **Export JSON** preserves each round, window ranking, test ledger, exclusions, signal decay and journal. CSV exports are also available.
5. **Validation** counts seven equally weighted checks. Defaults require profit factor ≥ 1.3, annualized Sharpe ≥ 1.5, end-of-session drawdown ≤ 15%, priced signal coverage ≥ 95% in every walk window and the holdout, at least 100 holdout trades, profitable walk windows ≥ 70% and positive holdout net after doubling modeled costs. Stress uses the same fills and requires nonzero costs. Daily Sharpe divides mean daily change on fixed starting capital by sample standard deviation and multiplies by √252 at a zero risk-free rate. A flat series has no Sharpe. When gains occur without losses the profit factor check passes. Missing prices reduce coverage and leave gaps in the chart. No-signal days are valid flat days.
6. **Signal decay** measures underlying directional moves at 5, 15, 30 and 60 minutes after the next open, restricted to first signals with all four horizons available that session. One basis point is 0.01%. The time-series IC is Pearson correlation of direction with raw forward returns. ICIR uses the mean divided by sample standard deviation of correlations across non-overlapping blocks of 20 matched signals. Undefined correlations are omitted and at least three valid blocks with varying ICs are needed. The diagnostic includes signals lacking an option price and cannot establish an executable option return.
7. **Paper monitor** can replay remaining archived sessions without refitting or changing the verdict. Separately enter subsequent simulated daily net P&L by date. The journal flags a drawdown breach or a nonpositive last 20 sessions. It has no link to real orders. The experiment menu and journal use browser local storage. Download JSON before clearing site data.

The holdout is isolated within a run. Overlap warnings use Alpha Engine history for that market in this browser and server workspace. Reused dates are exploratory. The tool cannot detect prior exposure in other tools or devices. Testing many variants increases false discoveries. The checks are research filters, not a multiple-testing-adjusted significance test. Freeze decisions before evaluating genuinely new data and check missing prices, costs and sensitivity to the largest gain.

### Strategy optimizer

Open **Quant Lab → Optimizer** to carry the current setup into a search, or open [Optimizer](http://127.0.0.1:3000/research) directly for the NIFTY EMA example. Choose a single signal, a saved setup or the current Lab vote. Enter distinct comma-separated values for one or two parameters. Each search compares 2–36 combinations. A zero disables the stop or target. The Lab controls entry times, expiry, coverage, slippage and any individual drawdown halt. Changing markets resets the slippage and clears the stop and target.

1. Pick the training share and minimum training trades. The split uses archived sessions in chronological order before filtering any prices. All candidates share the same training dates. A missing required price for any candidate removes the day for all. No signal earns zero.
2. Rank eligible candidates by highest net return, return minus maximum drawdown, or lowest drawdown. Ties favor higher net P&L, lower drawdown and finally the earlier grid entry. The winner starts the later test with fresh reference capital and a fresh halt. Only that winner runs on test dates.
3. Inspect test coverage and download the excluded dates. Training gaps reference the candidate IDs in the training CSV. A test with sparse option prices can be severely biased. Repeated searches on the same test period weaken its value as independent evidence.
4. **Inspect in Quant Lab** restores the winner on its test dates. **Add to portfolio** adds a strategy, equalizes the weights and selects the overlapping test period. Check the weights before interpreting the result. A transferred winner retains its training cutoff when saved through the Lab. Manually recreating a strategy cannot recover its history.

### Walk-forward optimization

[Walk-forward](http://127.0.0.1:3000/research#walk) runs the Optimizer grid repeatedly. Open it from Quant Lab to bring your vote, settings and dates. Select the initial training share, two to eight later test windows and either **Expanding history** or **Rolling history**. The defaults reserve 50% of sessions for initial training and split the remainder into four tests.

- Each selection uses only dates before the next test. Expanding starts at the first selected date every time. Rolling keeps the original count of training sessions. The boundary uses the unfiltered calendar. Candidates share the same priced training dates within a window. Earlier test dates may enter later training.
- Only the selected settings trade the next window. Tests never overlap. The account starts once and keeps its balance, peak and any halt across windows. A date without a signal earns zero. Missing prices are excluded. An entirely unpriced window has no return. An insufficient training sample stops the run and identifies the window.
- Select a window under **Training details** to see its scores. Export the selected configurations, all rankings, daily path, fills and exclusions. Exclusions can recur in different training windows. Compare the test coverage with the full calendar before relying on performance.

### Monte Carlo risk analysis

Select **Monte Carlo** above a completed Optimizer, Walk-forward or Portfolio chart. The simulation takes daily net changes as percentage points of initial capital from the displayed test or portfolio. It includes valid days without trades. It leaves out missing dates and days after a run-wide halt. At least ten observations and some variation from zero are required. Portfolio changes are sampled together to preserve the observed interaction between strategies.

A path starts at 100. Each block starts at a uniformly sampled session, follows the next included sessions in order and wraps at the end. The next block is sampled independently with replacement. A block of one samples days independently. Omitted calendar gaps may separate adjacent included sessions. The default is 1,000 paths of 60 sessions in five-session blocks with seed 42. Change the seed for a different sample or keep all inputs unchanged to reproduce the same paths.

Daily P&L uses fixed starting size. The drawdown threshold counts paths that reach the specified decline from their own peak. A threshold breach does not halt a simulation. A path reaching zero or below retains that loss and freezes. The fan shows pointwise percentiles of the index. The 95th percentile of maximum drawdown is computed from the worst drawdown of each whole path. **Paths CSV** gives final outcomes and breach dates by path number. **Percentiles CSV** gives the band at each simulated session. These are conditional simulations. Sparse or biased prices, unseen market events, overfitting and changes to liquidity can all limit their usefulness.

### Portfolio backtesting

Open [Portfolio](http://127.0.0.1:3000/research#portfolio) to run the three-strategy example. The Portfolio tab in Quant Lab uses the current setup as its first strategy. Choose 2–6 strategies with distinct names and positive weights totaling 100%. **Save mix** replaces the one portfolio stored in this browser. **Load saved** restores the inputs. Select **Run portfolio** to recalculate.

- Dates apply to every strategy. Only dates present in every market with all required prices enter the calculation. Exports distinguish missing prices from dates outside the shared calendar. A quiet strategy contributes zero on a valid date.
- Each strategy runs independently. Its daily contribution in index points is its after-cost P&L divided by its own starting capital, multiplied by the weight in percent. For example, ₹1,000 divided by ₹100,000 at 40% weight adds 0.4 points. The reference is $10,000 for gold and forex. The index starts at 100 and adds the contributions without compounding. This assumes scalable positions and ignores lot constraints, margin, cross-account currency conversion and broker netting.
- An individual drawdown halt freezes that strategy. A portfolio halt freezes all positions after the triggering close, including when the index falls to zero or lower. Losses on the triggering day may exceed the limit. Correlations use daily contributions through that day, including zero-return days. A dash means too few days or no variation.
- Inspect the equity and drawdown charts, per-strategy costs and return contributions. Download the full trade log, daily path, allocations, correlations and exclusions. The on-screen log shows the last 20 fills. Research runs do not place orders or modify the execution ledger.

### Check the results before exporting

- Leave **Stop loss %** and **Target %** blank to use only the 15:15 IST open. Both percentages apply to the entry after slippage. NIFTY uses option premium. FX and gold use the long or short instrument price. A gap through a level uses the bar open. If both levels are touched within one candle and the open settles neither, the stop wins. The 15:15 candle contributes only its open. The exit time on a stop or target identifies its five-minute bar.
- **Available dates per strategy** includes each strategy’s own priced entries. A NIFTY stop or target needs a complete set of five-minute candles through 15:15 to compare with a time exit. **Common dates across strategies** enforces this requirement even without stops and excludes a date for every strategy if one signal lacks data. The comparison CSV includes the time-exit net on the same trades (`matched_net`) and the difference due to risk exits (`risk_delta`).
- **Walk-forward test** splits the chosen sessions into four chronological windows. It ranks the combination and its components by net P&L on earlier common dates and applies the winner to the next window. The first window contributes no test trades. A no-signal date contributes zero. Missing prices remove the date across candidates. Ties favor the first displayed candidate. The test needs a common date in every window and a disabled drawdown halt. Download the window CSV for training scores or the excluded dates CSV to identify missing contracts. Repeated tuning on the same period can still overfit.
- **Export paper plan** saves the selected result from the last completed run. It requires a stop, nearest expiry and no drawdown halt. Review the size, spread and symbol using the [monitor instructions](AUTOMATION.md#transfer-a-quant-lab-result-to-paper-trading). A plan does not start a process or connect to a broker.

### Lab archive and pricing

- The included archive spans 19 December 2025 through 18 December 2026. `web/intraday/signal_bars.csv` contains aligned five-minute sessions. `data/entries.csv.gz` includes NIFTY candidate premiums keyed by session, entry time, side and alternate-expiry flag. See `web/intraday/README.md` and `web/intraday/sources.csv` for the original study and source details.
- NIFTY includes 246 regular index sessions. Bullish signals buy one call lot and bearish signals buy one put lot. Nearest expiry includes same-day contracts. The index close determines the strike, rounded to 50 with ties up. The same contract is sold at exit. The simulation starts at ₹100,000. Each side applies 5 basis points of adverse slippage by default with ₹0.05 tick rounding, plus the study's estimated brokerage, charges, GST and taxes.
- NSE archives validate contracts, lot sizes and daily price ranges. Intraday prices come from public vendor archives and some sparse ticks. A candle open may differ from the first executable quote. The log shows specific observed times for tick data. The archive contains prices for 28,454 of 34,932 possible nearest-expiry entries. Missing prices exclude that attempt from P&L and prevent any retry that day. The resulting sample can be biased.
- Run `python -m execution.cli audit-nifty --by-month` to verify the packaged nearest-expiry coverage. Of 34,932 possible entries, 22,007 have complete five-minute paths, 6,447 have boundary prices without the required contract candles, and 6,478 lack an entry. October 2026 has no complete nearest-expiry paths. The default RSI plus Bollinger example has 234 time-only trades and 181 on common complete dates. Coverage can materially change apparent returns.
- **Mixed expiries** can substitute an available longer-dated contract when the nearest entry is missing. This changes the exposure. In 2026, the alternate plan uses 29 December expiry on 23 September–7 October with a listed 500-point strike grid, 9 November expiry on 8 October–4 November and 29 December expiry on 5 November–15 December. No substitution is made after entry. This optional plan does not guarantee prices for custom rules.
- Spot XAU/USD uses one ounce per trade, $10,000 starting capital and 1 basis point of adverse slippage per side by default. The five-minute candles come from `web/intraday/xau-study.zip`. The Kraken perpetual has a separate price series and funding model.
- Seven major forex pairs have 259 complete sessions each. USD/INR has 54 sessions from 29 September 2026. The archive uses indicative OANDA-labelled and Yahoo Finance prices. Vantage MT5 quotes and spreads may differ. Each simulation starts at $10,000, takes long or short positions of about $9,500 and applies 1 basis point per side by default. USD-base pairs convert quote-currency P&L to dollars at the reference exit rate.

## Comparing quantitative strategies

Use **Compare strategies** on a finished backtest. It reuses that run's saved observations, capital, costs, contract choices and risk limits. Edit the settings of any rule and run a new test to include your changes. Each rule has its own warm-up. The comparison reports any rule that lacks data or time to enter. A valid test with zero trades has no win rate.

The small equity charts share a scale and use 48 samples. The statistics use the full replay. Use **Export CSV** to save the comparison. Click **View** to inspect the individual trade log.

The table gives the editable NIFTY defaults. Lookbacks count completed bars in candle mode. The first decision determines a possible fill at the next observation. A new opposite signal takes precedence over a neutral exit. NIFTY uses bullish and bearish signals to buy calls and puts respectively. NSE cash, crypto and forex use the same rules except opening range, enter long on bullish signals and exit on bearish signals or the specified neutral exit.

| Rule | Default parameters | Signal and exit |
| --- | --- | --- |
| EMA crossover | 5 and 13 | Bullish above the slow EMA, bearish below it. The two averages use index closes. |
| MACD crossover | 6, 13 and 5 | Follow the sign of the fast minus slow EMA less its signal EMA. The signal EMA starts after the slow EMA warms up. |
| Supertrend | ATR 10, multiplier 2 | Seed Wilder’s average true range with a simple mean. Initial direction follows the close against the bar midpoint, using the last price change on a tie. Reverse beyond the opposite trailing band. |
| Regression trend | 12 bars, minimum R² 0.55 | Fit a line to log closes and follow its slope if the fit meets the threshold. Exit on a flat or reversed slope. |
| Kaufman efficiency | 10 changes, minimum 0.45 | Divide net change by the sum of absolute changes. Follow its sign when the magnitude reaches the minimum. Exit on a flat or reversed direction. |
| Keltner breakout | 15 bars, width 1.5 ATR | Trade a close outside an EMA channel using Wilder ATR. Exit at the center line. |
| Opening range breakout | 15 minutes, 0 bps | Build the high and low starting at 09:15 IST. Enter on a later close beyond the buffered range and exit at its midpoint. NIFTY only. |
| Donchian breakout | 10 bars, 0 bps | Compare the close with the previous bars’ high and low plus an outward buffer. Exclude the current bar. Exit at the channel midpoint. |
| Rate of change | 5 bars, 0.15% | Follow the sign of the percentage move once its magnitude reaches the threshold. Exit on a return through zero. |
| CUSUM momentum | 10 returns, trigger 3, drift 0.25 | Divide each log return by the preceding window’s population standard deviation. Accumulate positive and negative changes separately with a drift allowance. A trigger gives a directional signal and resets both sums. Zero volatility clears the sums. |
| RSI reversal | 14 bars, 30 and 65 | Bullish at or below the lower level, bearish at or above the upper level. Hold between them. |
| Bollinger reversion | 14 bars, 1.8 standard deviations | Turn bullish at the lower band and bearish at the upper band. Exit at the mean. Bands use the population standard deviation including the current close. |

Opening range, Donchian, Keltner and Supertrend use index highs and lows when available. A close-only file or a quote feed gives an approximation based on observed prices, which can miss intrabar moves. The opening range needs observations from the first minute of the session and all opening candles for a bar replay. For example, on 5-minute bars the 09:15, 09:20 and 09:25 candles define the default range. The 09:30 candle can signal a breakout when it closes, and the 09:35 open is the earliest fill.

A comparison is exploratory. Choosing the best result on one sample can overfit it. Check performance on separate sessions that you did not use to choose the rule or its settings, including different volatility conditions and expiries.

## Intraday NIFTY 50 options

Choose **NIFTY** for long calls and puts. The separate **NSE** tab handles cash equities. The default is one lot, 5-minute bars, a 5/13 EMA rule on the index, at-the-money strikes when a chain is available, and a 15:15 IST exit. These are editable examples. Check the selected expiry, order quantity, cash limit and costs before testing.

- **Entry and exit** use NIFTY 50 signals. The EMA rule holds CE when fast exceeds slow and PE when fast is below slow. RSI buys CE at the lower threshold and PE at the upper threshold. A reversal exits the old side before entering the other. Calls-only and puts-only modes exit on opposite signals. The index has no executable order book or aggressor volume.
- **Strike selection** can use a fixed pair or the nearest 50 points at the time of a signal, with ties rounded up. ATM holds the same contract until exit. A missing ATM premium stops the simulation with a data error. An expiry is fixed for a run. No leg is written short.
- **Fills** use the next premium open for candles or ask and bid for quote snapshots, rounded adversely to tick size after slippage. Cost and proceeds use the selected number of whole lots times the contract's lot size. The simulator skips orders that exceed the cash limit. Profit and loss come from option fills. The chart baseline scales the index return to starting capital. The Index tab shows entry sides and exits.
- **Intraday risk** is evaluated per observation. A premium stop or target schedules a next-observation exit, then waits for a change of signal before re-entering that side. The drawdown halt lasts for the whole run. Signals warm up again each day. Scheduled exits use the first observation at or after the cutoff, so choose a cutoff aligned with the bar interval. A truncated session closes at its final available price and is marked in the log. No expiry exercise, settlement, holidays or special sessions are modeled. A paused or disconnected forward session cannot guarantee an exit.
- **Costs** are estimates based on [Zerodha charges](https://zerodha.com/charges/). The preset applies ₹20 per executed order, 0.03553% exchange turnover charge, ₹10 per crore SEBI fee, 18% GST on those three components, 0.003% buy-side stamp duty and 0.15% sell-side STT on premium. The schedule is applied to every test date. Historical rates, account terms, minor levies, broker rounding and special charges may differ. Select custom basis points to replace the estimate. This is not a broker contract note.

### NIFTY data

The Cloud preview includes one illustrative regular session on 18 December 2026, with 22 and 29 December expiries. It combines samples from NSE intraday option charts with NIFTY 50 minute candles from Yahoo Finance. Each minute uses the first and last available option samples, then groups them into the chosen timeframe. Chart samples can miss trades and spreads and are unsuitable for tick-accurate execution research. One session cannot establish a strategy's performance. The downloadable package opens a visibly labeled synthetic session and includes a synthetic paired file in `examples/nifty.csv`.

For **Zerodha Kite**, configure the local server as described below. Select an expiry and fixed strike from the [NFO instrument master](https://api.kite.trade/instruments/NFO). The server matches the CE and PE by expiry, strike, tick and lot size. The [NSE contract specifications](https://www.nseindia.com/products-services/equity-derivatives-contract-specifications) and [market lot file](https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv) are reference sources. Never assume the same lot size for all dates.

Kite history reads completed NIFTY 50, CE and PE candles for currently listed contracts with matching timestamps. For older expired options, use archived CSVs because the [Kite historical API](https://kite.trade/docs/connect/v3/historical/) does not provide continuous expired option chains.

For **Import CSV**, supply one expiry per file and at most 50,000 rows or 8 MB. Use a comma-separated header like this one.

```text
timestamp,index_close,expiry,strike,lot_size,ce_open,ce_close,pe_open,pe_close
2026-12-18T09:15:00,25602.35,2026-12-22,25600,65,145.50,151.25,132.15,127.00
```

For range-based strategies, add `index_high,index_low` together. Add `index_open` for candlesticks. The technical chart switches to a closing-price line when any OHLC field is missing. The low and high must include the close and be consistent across strikes at each timestamp. Use ISO dates and bar start timestamps in Indian time. Explicit offsets are converted to IST. For quote snapshots replace the last four fields with `ce_bid,ce_ask,pe_bid,pe_ask`. To use ATM mode, repeat each timestamp for every available strike and keep the index close identical. Keep the same strikes throughout a file. CSV premiums use a ₹0.05 tick. Choose the matching source timeframe because imports are not resampled.


## Broker setup

### Zerodha Kite for NSE and NFO

Use an active [Kite Connect](https://kite.trade/docs/connect/v3/) app with market quote and historical candle access. Use the [official login flow](https://kite.trade/docs/connect/v3/user/) to obtain an access token. Supply the API key and current access token to the local server through your process environment. Refresh the token when it expires. No app secret is required by Strata.

For example, in PowerShell 7, use masked prompts before starting the server.

```powershell
$env:KITE_API_KEY = Read-Host 'Kite API key' -MaskInput
$env:KITE_ACCESS_TOKEN = Read-Host 'Kite access token' -MaskInput
.\.venv\Scripts\python.exe app.py
```

Choose **NIFTY → Zerodha Kite** for listed options. For cash equities choose **NSE → Zerodha Kite**. Enter the exact cash equity symbol, such as RELIANCE. Strata reads [instrument identifiers](https://kite.trade/docs/connect/v3/market-quotes/) and [historical candles](https://kite.trade/docs/connect/v3/historical/). Intraday history is subject to Kite range limits. Historical candle volume alone cannot identify trade aggressors or reconstruct depth.

### Vantage MT5 for forex and crypto

1. Install the Windows dependencies above on the same PC as the terminal. Use your signed-in Vantage MT5 terminal and add the exact symbol, including any broker suffix, to Market Watch. Examples are EURUSD and BTCUSD where available.
2. In PowerShell, set `$env:ENABLE_MT5 = '1'` and run `.\.venv\Scripts\python.exe app.py`. If the server was already running, restart it from this shell.
3. Select **Forex** or **Crypto**, then **Vantage MT5**. Choose a USD-quoted symbol. The integration checks the connected account company or server, symbol visibility and profit currency. It uses the [MetaTrader 5 Python interface](https://www.mql5.com/en/docs/python_metatrader5) for historical rates.
4. Export bars from MT5 for use on another computer.

The broker paths were tested with mocked responses. Confirm availability and time settings against your own terminal before relying on a result. No broker accounts are connected in the Cloud preview.

## Other markets and order flow

Upload a single instrument in ascending order, with unique timestamps. CSV, semicolon and tab separators are accepted. The maximum file size is 8 MB or 50,000 observations. Use ISO 8601 or Unix seconds, milliseconds or microseconds. Timestamps with an explicit zone become UTC. Naive times are used as supplied. Select the source timeframe, as imports are not resampled. Intraday provider timestamps are shown in UTC and daily labels follow the provider's trading date.

| CSV type | Required headers | Use |
| --- | --- | --- |
| Price bars | timestamp, open, high, low, close | Price strategies |
| Classified bars | timestamp, open, high, low, close, volume, buy_volume | Volume delta |
| Top of book | timestamp, bid, ask, bid_size, ask_size | Book imbalance and price strategies |
| Quote prices | timestamp, bid, ask | Price strategies with observed spread |

MT5 bar exports with separate DATE and TIME columns are supported. The other two files in `examples` contain generated one-minute observations. Load `depth.csv` for book imbalance or `trades.csv` for volume delta. For a public example of actual traded volume, use **Crypto → Public history → BTCUSDT → Volume delta**. Public crypto prices and volume come from [Binance spot klines](https://github.com/binance/binance-public-data). USDT and USD are separate quote units. Public NSE and indicative forex series come from Yahoo Finance. Those series can differ from broker quotes. Where an indicative FX close is outside the reported bar, the high or low is expanded to contain open and close.

## Simulation details for cash equities, forex and crypto

- **EMA crossover** goes long when the fast EMA exceeds the slow EMA and exits at or below it. **RSI reversal** buys at or below its lower threshold and exits at or above its upper threshold. NautilusTrader supplies the EMA and RSI indicators.
- **Volume delta** uses 100 × sum(2 × buy_volume − volume) / sum(volume). **Book imbalance** uses 100 × sum(bid_size − ask_size) / sum(bid_size + ask_size). Both apply the chosen rolling window, buy at the positive threshold and exit at the corresponding negative threshold.
- Decisions use completed observations. Orders fill at the next bar open or next quote's ask for buys and bid for sells. Slippage worsens both sides. Fees apply per fill. One basis point is 0.01%. Simulations liquidate any remaining position on the final replay close. Live quote mode marks long positions at the bid.
- Equity is free cash plus marked holdings. Drawdown is the percentage decline from peak equity, including starting capital. Hitting the drawdown limit blocks new buys for that session. A stop or risk exit is evaluated at observation time and fills on the next observation. Losses can exceed those thresholds. Buy and hold invests the whole balance without fees from the first open. Win rate and profit factor use closed trades after costs.
- The model holds one long position or cash, uses whole NSE shares and whole underlying forex units, and supports fractional crypto units. It assumes sufficient liquidity. It omits leverage, short sales, CFD contract sizing, margin, swaps, queue position, partial fills, exchange-specific fees, taxes and corporate-action cash flows. Broker depth is venue-specific. The public data, synthetic samples and backtest results do not predict live returns.

## Code and verification

- `core/nifty.py` and `core/nifty_data.py` handle NIFTY intraday execution, contract matching and paired premium data.
- `core/engine.py` handles signal dispatch, accounting and risk checks.
- `core/strategies.py` contains the breakout, momentum, regression, Bollinger, MACD and Supertrend calculations.
- `core/validation.py` implements repeated walk-forward selection and daily block resampling.
- `core/research.py` runs chronological parameter searches and fixed-weight portfolios.
- `core/feeds.py` validates imports and reads historical and broker data.
- `app.py` serves the API and interfaces under `web`.

Run `python -m unittest discover -s tests -v` with the virtual environment active. Tests cover signal values, look-ahead checks, comparison behavior, the fill model, cash reconciliation, risk limits, missing data and simulated broker responses.

The research review covered [NautilusTrader](https://github.com/nautechsystems/nautilus_trader), [HftBacktest](https://github.com/nkaz001/hftbacktest), [vectorbt](https://github.com/polakowo/vectorbt) and [TensorTrade](https://github.com/tensortrade-org/tensortrade). Only NautilusTrader is a runtime trading-library dependency. The order flow rules and simulator are local implementations. HftBacktest's full-depth queue simulation, vectorbt parameter sweeps and TensorTrade reinforcement learning are outside this version.

Inter and Lucide assets are distributed with their notices under `LICENSES`. Python dependencies retain their respective licenses.
