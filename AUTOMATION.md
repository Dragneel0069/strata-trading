# Automation, monitoring and recovery

The web app has no order routes. Use the execution CLI from the project root with the environment described in the [README](README.md). Every command defaults to paper mode. No plan is loaded at startup.

## Check the paper workflow

These commands work offline with the packaged data and a fresh ledger.

```sh
python -m execution.cli --db data/replay.sqlite3 demo-run
python -m execution.cli --db data/replay.sqlite3 status
python -m unittest discover -s tests -v
```

The demo simulates one historical NIFTY trade and one gold trade where data permits. It uses one NIFTY lot and 0.01 gold lots at 100 ounces per lot. Use another database for a new replay because the same session key cannot be executed twice.

To check a paper exit with your own quotes, create `quotes.json` containing `{"NIFTY26D2225600CE": 70}`. The contract name is an example. Paper market orders apply adverse slippage to a reference price. Limits assume immediate fills within the stated limit. Resting queues, available size and missed fills are outside this model.

```sh
python -m execution.cli --db data/test.sqlite3 order --broker zerodha --symbol NIFTY26D2225600CE --side BUY --qty 65 --price 100 --sl-pct 20 --strategy offline --idempotency-key test-1
python -m execution.cli --db data/test.sqlite3 monitor --broker zerodha --paper-quotes quotes.json --once
python -m execution.cli --db data/test.sqlite3 status
```

A time exit takes precedence if this runs after 15:15 IST. Offline MT5 paper orders need the actual `--contract-size` in underlying units per lot. Paper FX accounting supports a USD quote currency or a USD base with a symbol beginning with `USD`.

## Transfer a Quant Lab result to paper trading

1. Open `/quant`, set a stop loss, use nearest expiry, disable the research drawdown halt and run the test. Review the excluded dates and the walk-forward windows. Click the combined strategy or a single component in the comparison.
2. Click **Export paper plan**. Specify NIFTY lots or MT5 lots and an optional maximum spread percentage. Save the JSON file. The example below assumes you saved it as `nifty.json` in the project root.
3. Run `python -m execution.cli validate-plan --plan nifty.json` for a local check of the rules, parameter values, timing and size. This command does not verify broker availability, instrument listings or margin.
4. After checking the broker requirements below, start a paper monitor with a dedicated ledger. The monitor needs current broker quotes. An exported file has `"paper_only":true`. The CLI, monitor and strategy reject that plan in live mode. Keep the flag in place.

```sh
python -m execution.cli --db data/nifty-paper.sqlite3 monitor --broker zerodha --plan nifty.json --max-qty 65 --max-daily-loss 1000
```

A component export uses one vote from that rule. The combined export keeps the chosen vote threshold. Both carry tuned parameters, entry times and protective percentages. The monitor reads the broker’s current bid and ask. Historical coverage, dates, simulated fees and slippage remain research settings. Confirm the lot size and precise MT5 symbol, including any suffix, before use. A 0.01-lot gold position equals one ounce only if a lot contains 100 ounces. The quantity and loss limits above are examples.

## Forward testing and the local dashboard

### Rehearse on the archive

Open `/monitor`. Use a preset or transfer a paper plan from Quant Lab. Choose a session, number of lots, loss limit and spread. For FX or gold enter the underlying units per lot for your contract. Load the session, then step, play, jump to an event, close a paper position manually or finish the day. Export the event log before replacing the session. Reloading restores the last observation while the server retains that browser workspace (up to two hours idle). Restarting the server clears the replay.

The chart exposes successive five-minute opens from 09:15 IST. Only completed bars vote. The first qualifying signal gets one attempt at the next open. The archive supports nearest-expiry ATM NIFTY options only. A call or put is identified by date, strike and side. Its display ID is internal. Missing marks exclude the outcome. Stops win same-bar stop and target ties. The marked loss check runs at observations, so a gap or costs can exceed the limit. The scheduled exit uses the 15:15 open. The simulated timestamp on an intrabar exit identifies the bar. Exact trade times within the bar are unavailable.

The assumed percentage spread is split across the two sides of the quote. Enter a positive assumption when testing a spread cap. The paper engine applies adverse market slippage of 5 basis points on options and 1 on FX or gold, plus estimated NIFTY fees. Market depth, resting queues and historical spreads are unavailable. A capped premium uses the paper limit model. Gold and FX use USD accounting and omit broker commissions and swaps. Research settings such as custom slippage do not transfer. This historical exercise cannot measure future execution quality.

### Observe new sessions

Use one dedicated database per account and strategy under test. Run the paper monitor in the previous section with current broker quotes. In another terminal with the same environment and working directory, run the following commands.

```sh
python -m execution.cli --db data/nifty-paper.sqlite3 forward-report --broker zerodha
python app.py --monitor-db data/nifty-paper.sqlite3
```

Open `http://127.0.0.1:3000/monitor`, select **Broker ledger**, choose the broker and select **Paper**. For Vantage use `--broker vantage_mt5` with its ledger. The command reports only paper history. The browser can separately inspect recorded live activity. Selecting a mode never starts, stops or changes the execution process. Orders show the latest 100 entries. Positions and pending orders show all outstanding rows in the selected mode. The daily table groups realized P&L including fees by the position's trade date. Demo or manual trades in the same ledger also count. Export either table to CSV.

For an offline check, point both commands at the `data/replay.sqlite3` created by `demo-run`. A stopped heartbeat is expected. The running CLI writes status, configured limits, strategy summary and available floating P&L after each cycle. The dashboard hides floating P&L on an unhealthy or stale heartbeat (over 30 seconds), invalid quote or order-changing poll. Check the CLI and broker directly when status is stale, an issue appears or the kill switch is active. Historical ledger entries can remain visible while the monitor is stopped.

The HTTP server opens only the database supplied on startup, through a read-only SQLite connection. Keep it on loopback. The browser workspace ID is not an account login. Do not publish this server, put it behind a forwarding proxy or share ledger exports. Closing the site leaves the CLI running.

## Phase 7 · Broker readiness and risk checks

Open **Monitor → Broker ledger**. The entry checks use one read-only snapshot of the selected mode and broker. They show settlement status, overdue positions, missing stops, entry halts, position and order caps, available marks and daily loss. The Live view adds the weekday entry window. An empty or older database can lack the new monitor fields. Restart the updated monitor with its original ledger after checking the account. Never create a replacement ledger to clear a warning.

Use the CLI from the same environment as the monitor to include broker configuration. These examples read local settings and an existing ledger without contacting a broker.

```sh
python -m execution.cli --db data/nifty-paper.sqlite3 preflight --broker zerodha --mode paper
python -m execution.cli --db data/vantage.sqlite3 preflight --broker vantage_mt5 --mode live
```

For **preflight** and **alerts**, `--mode live` selects a ledger partition only. Neither command starts execution. Adding `--probe` to **preflight** explicitly requests read-only account, position and working-order checks. This requires the expected account pin even when inspecting paper mode. The real account enquiry can show exposure unrelated to simulated positions. Zerodha's adapter covers NFO intraday positions and orders. MT5 checks the connected Vantage USD account and permissions. Account identity is rechecked after the reads. Results expose configuration field names and counts. Never paste secret values into a command or report.

- **Blocked** (exit 1) indicates a failed prerequisite or unresolved risk. Investigate the indicated item first.
- **Review** (exit 2) indicates a caution such as an unverified account, missing automated entry plan, broker exposure to reconcile or at least 80% of loss capacity used.
- **Clear** (exit 0) means the checks in that snapshot passed. It does not authorize a trade or verify exchange holidays, margin, instrument liquidity, execution price or regulatory approval. A CLI account probe checks exposure counts. The live execution engine separately reconciles orders, quantities, accounts and position tickets before taking risk.

The dashboard checks local data only. A healthy monitor poll can be up to 30 seconds old. The manual live order gate requires a successful poll no older than 20 seconds and matching limits. Entry checks distinguish these thresholds. A current mark is necessary for open positions. The loss indicator combines realized P&L including recorded fees with floating P&L. Positive returns do not increase the displayed budget. Usage above 100% is possible with gaps, slippage or fees. Older monitor versions without order caps cannot report full readiness.

## Phase 8 · Local alerts and recovery

**Alerts only** filters the current checks to actionable items. **Checks CSV** includes all checks. **Monitor history** shows up to 50 saved transitions per broker and mode, including interrupted polls, halts and submission attempts. **History CSV** exports that list. Verify the final order state in Orders. A submission is not proof of a fill. A stopped process cannot log its own crash, so the last recorded heartbeat also matters. Automatic refresh runs while the page is open. Manual refresh shows a point-in-time snapshot.

Run an independent process to keep receiving local alerts if the execution monitor stops.

```sh
python -m execution.cli --db data/nifty-paper.sqlite3 alerts --broker zerodha --mode paper --watch
```

The watcher reads SQLite every three seconds. It prints a JSON line on startup and when health or alert conditions change. A missing ledger raises an alert without creating a file. A failed read never reports outstanding issues as cleared. Leave the watcher running in a separate terminal. It has no external delivery, trading or restart privileges. Ctrl+C stops only the watcher. Omit `--watch` for a single JSON snapshot with the same exit codes as preflight.

### Practice a recovery

Choose **Monitor → Recovery drill** or run `python -m execution.cli recovery-drill`. The paper engine creates a temporary database, buys a simulated NIFTY call, loses the quote and heartbeat, then reopens the same database. In the exercise a loss breaches the ₹1,000 limit, the position closes and a new order is rejected. The exercise uses fixed demonstration quotes. The scenario clock is 17 December 2026 IST. The export's `created_at` records when the test process wrote the order. Use the six step buttons to inspect each snapshot. **Start over** returns to the opening snapshot. The drill leaves your configured ledger and real accounts untouched.

For a real incident, open the recovery checklist, confirm orders and exposure at the broker and follow [Emergency stop and restart](#emergency-stop-and-restart). The dashboard does not send cancellations, start trading or clear a halt.

## Continuous operation

Use a dedicated account and a local SQLite file per broker and mode. All processes managing one account must use the **same absolute database path**. Separate copies cannot coordinate orders. Run one supervisor per account. Keep the terminal, machine and network awake, and synchronize the system clock. There is no installed background service. A process supervisor can restart the same command and database after a crash.

- `monitor` polls orders and positions every three seconds by default. Configure `--interval` between one and ten seconds. Without `--plan` it only manages existing exposure. `--once` performs one pass and exits.
- `--plan` explicitly enables automatic entries for the selected mode. Paper trading with a plan reads broker data and simulates all submissions. An offline quote file cannot be combined with a plan.
- The monitor uses the 09:15–15:15 IST weekday window for both brokers. It accepts fresh five-minute signals from 09:20 through 15:10. It rejects incomplete sessions and ignores signals at least one minute old. Holidays, special sessions and broker maintenance require operator checks.
- The first eligible signal can start one automated order per mode, broker, market and IST day. The plan uses the same voting rules as Quant Lab. The strategy uses only complete candles and never retries a missed historical signal.
- By default, NIFTY plans use the index close, nearest 50-point strike, nearest listed expiry, calls on bullish signals and puts on bearish signals. Only long MIS option entries are accepted. Plan size is whole lots. CLI quantities and limits are option units. Orders above the configured single-order freeze bound are rejected. Actual exchange limits can change.
- Vantage plans use the exact terminal symbol and size in lots. A protective stop is required for live entries. Pending limits and market deals use distinct MT5 operations. MT5 closes specify the confirmed position ticket. The ledger uses deal profit and available commissions, fees and swap. For USD-base forex pairs such as USDJPY, paper mode converts marks and realized P&L to dollars at the mark and exit price respectively.

### Optional plan controls

For a manually configured NIFTY paper plan, the following example uses nearest expiry, permits same-day expiry, and requests the at-the-money strike. The spread and premium filters are execution settings. Archived candles cannot validate these filters.

```json
{
  "market": "NIFTY",
  "rules": ["ema", "rsi"],
  "required": 2,
  "parameters": {"fast": 5, "slow": 13},
  "first_entry": "09:30",
  "last_entry": "15:10",
  "size": 1,
  "stop_pct": 20,
  "target_pct": 40,
  "expiry": "nearest",
  "skip_zero_dte": false,
  "strike_offset": 0,
  "max_premium": 200,
  "max_spread_pct": 1,
  "paper_only": true
}
```

- `skip_zero_dte` removes contracts expiring today before `expiry` chooses the first (`nearest`) or second (`next`) remaining expiry. The strike uses the NIFTY close rounded to 50 points with ties up. Each offset from −4 to +4 represents 50 points. Positive means further out of the money for either side. A missing or ambiguous contract blocks the trade.
- `max_premium` caps the NIFTY ask in rupees per unit. If eligible, the monitor uses a buy limit at that ask. Without a cap, it uses a market order with the existing protection setting. The monitor requests cancellation of outstanding automated entries at the first poll 60 seconds after the candle boundary. A fill can still race the cancellation. Only a terminal broker report clears the order.
- `max_spread_pct` applies to either broker and measures the bid–ask gap as a percentage of the midpoint. Quotes must have both sides and be at most 30 seconds old. The broker adapter checks the spread again before submission. Quotes can change after this check. A rejected signal is skipped. Monitor reports show the votes, direction and chosen instrument when available.
- A paper monitor can observe different signals and exits from a historical test because broker feeds and intrabar paths vary. NIFTY stops use the bid. Bearish NIFTY signals buy puts. A bearish MT5 signal sells the configured instrument.

For gold, an example plan is `{"market":"XAUUSD","rules":["channel"],"required":1,"size":0.01,"stop_pct":0.3,"target_pct":0.6,"paper_only":true}`. Use `--broker vantage_mt5` and adjust size and limits to the actual broker specification. Examples illustrate syntax, with no assurance of suitability or profit.

## Account checks and live boundaries

Keep credentials in the process environment or an untracked local `.env`. The CLI loads `.env` from its current directory. Never commit keys, access tokens, terminal data or ledgers.

- Zerodha requires `KITE_API_KEY`, a valid daily `KITE_ACCESS_TOKEN` and market data access. For live execution set `KITE_USER_ID` to the expected profile ID. `KITE_STATIC_IP_CONFIRMED=1` is a local operator assertion after broker whitelisting. It cannot verify exchange approval, regulatory compliance or the actual network path. Use `kite-check` to check connectivity.
- Vantage requires a Windows MT5 terminal, the dependencies in `requirements-mt5.txt` and `ENABLE_MT5=1`. For execution, pin `VANTAGE_LOGIN` and `VANTAGE_SERVER` to the expected trading account. The adapter requires a connected Vantage USD account with trading and expert permissions. Use a demo environment first.
- Live mode needs both the live flag and the confirmation token defined in `execution/cli.py`. Omission or a mismatch prevents live submission. The live monitor requires explicit `--max-qty` and `--max-daily-loss`. A separate live `order` command checks the monitor heartbeat, broker, ledger and limits. Specify the same daily loss limit and equal or smaller quantity and position caps. `--once` cannot arm new automated entries. A live monitoring pass can **send real exits or cancel orders** even without an entry plan.
- Each pass compares broker orders, quantities and tickets with the ledger. Unavailable, inconsistent or unmanaged exposure blocks new risk. The CLI and monitor cannot guarantee execution price, latency or availability. Local NIFTY stops need the monitor running. MT5 can additionally enforce native SL/TP. A closed market, disconnection, stale quote, expired token or broker rejection can prevent timely exits. Verify fills and protective orders directly at the broker. Zerodha charges are estimates.

## Emergency stop and restart

1. Use `python -m execution.cli --db PATH kill --reason "operator stop"` against the same ledger. This persists a block on new entries. A **running monitor** requests cancellation of remaining entries and closes verified exposure, waiting for broker confirmation. A kill command alone cannot flatten a disconnected account.
2. Review the monitor's JSON output and `status`. Monitor reports identify unresolved symbols. Compare orders, fills, tickets and remaining quantities directly with the broker. If automation is offline or a close cannot be verified, manage exposure directly with the broker. Stopping the process leaves orders and positions at the broker intact.
3. Restart with the same database, account and mode. SQLite records intent and a unique broker tag before dispatch. A missing reply triggers lookup by tag or broker order ID. Unresolved orders stay blocked. Never change keys, delete the database or resubmit as a substitute for checking the broker.
4. If the broker has no reliable history, independently verify that all orders are terminal and the account is flat. Preserve the old ledger for audit. Legacy live ledgers from the acknowledgement-based engine require this same audit and a fresh ledger. A new ledger resets local counters, so wait for a new session or account for prior losses separately.
5. `reset-kill` requires a ledger without open positions or outstanding orders. Verify the broker is also flat before resetting. Daily loss checks use IST session dates, realized P&L and current marks. Monitoring after 15:15 requests an immediate close of confirmed overdue positions.

## Research checks

`core.walkforward.evaluate_nifty_sl_tp` reports excluded dates, a no-stop baseline on the same contracts, and `delta_vs_matched`. Use `matched_coverage=True` for the same complete-bar requirement on a standalone no-stop run. Coverage differences can bias results. No missing candles are fabricated. A time exit uses the opening print of the exit bar, ignoring its subsequent high and low.

`core.walkforward.walk_forward(market, candidates, n_folds=4)` uses expanding training windows and a disjoint next test fold. Each candidate specifies `rules`, `required` and optional stop and target values. NIFTY uses percentages and spot markets use basis points. It excludes unavailable dates across all candidates and reports them. The first fold is training only. The original individual strategy folds are descriptive summaries.
