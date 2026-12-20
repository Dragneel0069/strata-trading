# Strata five-minute intraday study

Extract the entire ZIP and open `report.html`. The report works offline. It covers 19 December 2025 through 18 December 2026, with all times in India Standard Time (UTC+05:30). The chart switch changes the balance curve. The main metrics and ranking stay on the fixed-size scenario, with separate columns for higher costs and the 20% drawdown halt.

## Scope and limits

The 17 previously tested signals and a 15-minute opening range breakout run on completed five-minute bars. Two fixed-direction controls start at 09:20. Every rule resets at 09:15, takes at most one trade per session and exits at the start of the 15:15 bar. Bar times denote starts. An entry is scheduled five minutes after the signal bar's start. Signals ending at or after 15:15 cannot open positions. The study uses a time exit in place of strategy exits and stops. Volume delta and book imbalance need historical aggressor trades and depth that were unavailable across this window.

NIFTY 50 determines direction. A bullish signal buys one call and a bearish signal one put. The nearest-expiry scenario includes same-day expiry. Strike is the signal close rounded to the nearest 50, ties up. The position keeps that exact contract. Fills use the observed option premium with estimated fees. The seven missing sessions are 23–25 and 28–30 September plus 1 October 2026. Three further entry prices are missing at 10:20 on 30 November and 7 December. This leaves 4,490 of 4,624 strategy and control signals priced across 239 sessions. P&L excludes unpriced signals.

The separate mixed-expiry scenario prices the same signals. For the 134 missing entries, it substitutes the 29 December contract. The September and early October gap uses the closest listed strike on a 500-point grid. The three other entries use a 50-point grid. No trade changes contract after entry. All 4,624 signals have entries and exits in this test. Evaluate these two scenarios separately.

The option archive has three formats. Minute bars are grouped into five-minute windows. For fills the first minute of that window must have a valid open and positive volume. Pre-aggregated five-minute candles use their recorded open. Some nearer expiries from 5 October through 15 December have only selected tick observations near the required boundaries. In those cases we used the first observed trade for that contract in the first ten seconds, with the exact time in the ledger. Actual tick exit timestamps range from 15:15:00 to 15:15:02. No precise second is assumed for a candle open. These are simulated execution prices. Sparse trade updates can differ from the first exchange transaction or an executable bid or ask.

NSE daily archives confirm contract, strike, lot, expiry, nonzero activity and premium price range. Five-minute index signals use Upstox data. The daily checks do not certify individual intraday prints. On 6 March the vendor index high exceeded the NSE high by 0.10 point. Vendor bars were retained as published. For overlapping option archives we use tt before ub, and ub before mb. On 70 overlapping tt/ub price points the feeds differed, by at most ₹1.49. Exchange prices and broker fills can differ further.

Every forex pair is an independent USD account with long and short entries and up to $9,500 in fixed exposure. The seven majors have 259 complete sessions, including six Yahoo sessions where OANDA-labelled data were missing or incomplete. USD/INR is an indicative 54-session spot sample from 29 September through 18 December, separate from NSE currency futures. All pairs use the same IST window. No Vantage MT5 account or broker fill data were used.

See the report for costs, slippage and drawdown definitions. The biggest full-window P&L can conceal substantial interim losses. The 20% halt acts at session end and stays in effect for the remaining test. Comparing many rules in the same year can overstate performance. These results are historical and have no out-of-sample validation.

## Files

- `summary.csv` contains 200 independent results, including controls and the two NIFTY scenarios. Net values are in the row's currency. `charges` contains fees only. `total_cost` includes slippage.
- `trades.csv` lists all signals, including unpriced entries. `net_after_20pct_halt` is blank for trades excluded by the halt. `stress_net` uses higher costs. `monthly.csv` contains fixed-size P&L.
- `coverage.csv` lists session counts and data sources. `unpriced.csv` lists the missing nearest-expiry signals.
- `signal_bars.csv` contains the NIFTY 50 and spot FX five-minute bars used by the rules.
- `option_bars.csv` contains 110,303 five-minute observations for selected contracts, including alternative maturities. This is a contract subset. Tick-only samples appear separately in `option_marks.csv`. No missing OHLC is interpolated. `traded_minutes` counts observed minute bars in a bucket and is blank for native five-minute bars.
- `option_marks.csv` contains the candidate entry and exit observations and the corresponding exchange range, lot and token. `hm` is the IST bar start. `print` gives exact observed time for ticks and bar time for candles. `volume` is the observed minute or bar volume, or the latest trade quantity for ticks. `first`, `hi`, `lo` and `size` describe the whole NSE session and are used for data validation only.
- `sources.csv` lists public input references. For ticks, checksums cover the local selection only. Vendor links can change as contracts expire or rolling data moves on. The supplied replay reads local inputs.

## Reproduce and verify

Use Python 3.12 in a virtual environment. From the `reproduce` folder run

```sh
python -m pip install -r requirements.txt
python rebuild.py
python verify.py
```

The first command installs dependencies. The two Python scripts run without a network connection. The rebuild regenerates all signals and fits no parameters. It uses the saved Parquet inputs in `results`, writes new ledgers to `reproduce/report` and compares all five CSV outputs against the supplied results. The verification script checks timing, premiums, contract identity, FX reference prices, trade counts, drawdowns and P&L totals. Source data remain subject to each provider's terms.
