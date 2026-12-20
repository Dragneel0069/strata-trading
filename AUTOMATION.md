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

To check a paper exit with your own quotes, create `quotes.json` containing `{"NIFTY26D2225600CE": 70}`. The contract name is an example. Paper orders simulate fills at a reference price with slippage. They do not model a resting order queue.

```sh
python -m execution.cli --db data/test.sqlite3 order --broker zerodha --symbol NIFTY26D2225600CE --side BUY --qty 65 --price 100 --sl-pct 20 --strategy offline --idempotency-key test-1
python -m execution.cli --db data/test.sqlite3 monitor --broker zerodha --paper-quotes quotes.json --once
python -m execution.cli --db data/test.sqlite3 status
```

A time exit takes precedence if this runs after 15:15 IST. Offline MT5 paper orders need the actual `--contract-size` in underlying units per lot and assume USD profit currency.

## Continuous operation

Use a dedicated account and a local SQLite file per broker and mode. All processes managing one account must use the **same absolute database path**. Separate copies cannot coordinate orders. Run one supervisor per account. Keep the terminal, machine and network awake, and synchronize the system clock. There is no installed background service. A process supervisor can restart the same command and database after a crash.

- `monitor` polls orders and positions every three seconds by default. Configure `--interval` between one and ten seconds. Without `--plan` it only manages existing exposure. `--once` performs one pass and exits.
- `--plan` explicitly enables automatic entries for the selected mode. Paper trading with a plan reads broker data and simulates all submissions. An offline quote file cannot be combined with a plan.
- The monitor uses the 09:15–15:15 IST weekday window for both brokers. It accepts fresh five-minute signals from 09:20 through 15:10. It rejects incomplete sessions and ignores signals over one minute old. Holidays, special sessions and broker maintenance require operator checks.
- The first eligible signal can start one automated order per mode, broker, market and IST day. The plan uses the same voting rules as Quant Lab. The strategy uses only complete candles and never retries a missed historical signal.
- NIFTY plans use the index close, nearest 50-point strike, nearest listed expiry, calls on bullish signals and puts on bearish signals. Only long MIS option entries are accepted. Plan size is whole lots. CLI quantities and limits are option units. Orders above the configured single-order freeze bound are rejected. Actual exchange limits can change.
- Vantage plans use the exact terminal symbol and size in lots. A protective stop is required for live entries. Pending limits and market deals use distinct MT5 operations. MT5 closes specify the confirmed position ticket. The ledger uses deal profit and available commissions, fees and swap. Paper plans require USD-quoted instruments.

Example paper strategy file `nifty.json` for testing only

```json
{"market":"NIFTY","rules":["sweep","fvg","bos"],"required":2,"size":1,"stop_pct":30}
```

```sh
python -m execution.cli --db data/nifty-paper.sqlite3 monitor --broker zerodha --plan nifty.json --max-qty 65 --max-daily-loss 1000
```

For gold, an example plan is `{"market":"XAUUSD","rules":["channel"],"required":1,"size":0.01,"stop_pct":0.3,"target_pct":0.6}`. Use `--broker vantage_mt5` and adjust size and limits to the actual broker specification. Examples illustrate syntax, with no assurance of suitability or profit.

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
