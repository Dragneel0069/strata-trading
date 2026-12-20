# Strata • Phase 9 and 10 test output

[Application source](https://github.com/Dragneel0069/strata-trading/tree/31dce485045202610022f60029f495814b4240a3) · [Optimizer video](optimizer.mp4) · [Portfolio video](portfolio.mp4) · [All 5,625 clicks](clicks.csv) · [Button audit](buttons.csv) · [19 workflow logs](runs.csv) · [169 automated tests](tests.txt) · [Extracted ZIP run](ZIP-test.txt)

These are Chromium recordings and downloads from a local, disposable test installation. The videos were converted from WebM to H.264 at seven frames per second. Tests used public prices, archived data, simulated orders and isolated ledgers. No real order was sent. The application and evidence use separate branches. Follow the application source link above to run this version.

## Phase 9 • NIFTY 50 options

[Full screenshot](optimizer.jpg) · [Mobile](optimizer-mobile.jpg) · [Drawdown](optimizer-risk.jpg) · [Quant Lab inspection](optimizer-inspect.jpg) · [Winner in portfolio](optimizer-portfolio.jpg) · [Click log](optimizer.csv)

| Period | Sessions used | Net P&L | Return | Max drawdown | Win rate |
| --- | ---: | ---: | ---: | ---: | ---: |
| Training from 19 Dec 2025 to 31 Aug 2026 | 172 / 172 | ₹106,760.43 | 106.76% | 14.70% | 43.60% |
| Later test from 1 Sep to 18 Dec 2026 | 27 / 74 | ₹22,100.51 | 22.10% | 9.84% | 51.85% |

The optimizer compared nine EMA pairs on the earlier dates. The highest training return selected 3 and 34. **47 of 74 later sessions lacked an entry price.** Missing sessions can bias the result. The 27 filled trades comprised 14 calls and 13 puts. All exited at 15:15 IST. The net figure includes ₹2,063.24 in costs. Starting with ₹100,000 gave a final balance of ₹122,100.51.

[All nine training rows](research-optimizer-training.csv) · [27 trades](research-optimizer-trades.csv) · [Daily balances](research-optimizer-daily.csv) · [Excluded dates](research-optimizer-gaps.csv)

| Date in 2026 | Contract | Quantity | Buy at 12:05 IST | Sell at 15:15 IST | Net P&L |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 Sep | 24,100 CE | 65 | 54.70 | 7.60 | −₹3,111.25 |
| 2 Sep | 23,800 PE | 65 | 111.35 | 78.00 | −₹2,227.95 |
| 18 Dec | 25,700 CE | 65 | 142.50 | 188.70 | +₹2,928.07 |

![NIFTY optimizer showing the missing dates warning](optimizer-mobile.jpg)

### Gold strategy sweep

[20 XAU/USD results](gold-holdouts.csv) · [Parameter grids and visible browser results](grids.csv)

The browser ran all 20 single-signal presets at nine combinations each. Each preset selected its parameters on 180 sessions through 1 September 2026. The later window covered 78 sessions from 2 September to 18 December. Of these 20 results, fair value gap with a 0.3% stop and a 1% target had the highest later return at $146.33, or 1.463%, with 0.99% maximum drawdown. Comparing presets after observing the test data introduces selection bias. The ranking is exploratory.

## Phase 10 • Portfolio

[Full screenshot](portfolio.jpg) · [Mobile](portfolio-mobile.jpg) · [Drawdown](portfolio-risk.jpg) · [Halt test](portfolio-halted.jpg) · [Click log](portfolio.csv)

| Strategy | Starting weight | Trades | Net P&L at original size | Contribution in points |
| --- | ---: | ---: | ---: | ---: |
| NIFTY EMA 5/13 | 40% | 235 | ₹11,554.84 | +4.621936 |
| XAU/USD Donchian breakout 10 | 35% | 235 | $298.16 | +1.043560 |
| EUR/USD RSI 14 | 25% | 235 | −$682.98 | −1.707450 |
| Portfolio | 100% | 705 | | +3.958046 |

The fixed-weight index grew from 100 to 103.958046 with a **35.8336% maximum drawdown**. The simulation used 235 of 244 shared sessions from 19 December 2025 to 18 December 2026. Nine shared dates had missing prices. Another 17 dates were outside the common calendar. Index points use each strategy’s P&L relative to its own reference capital. There is no compounding, cross-account conversion, margin model or broker netting.

[Allocations](research-portfolio-allocations.csv) · [705 trades](research-portfolio-trades.csv) · [235 daily rows](research-portfolio-daily.csv) · [Correlations](research-portfolio-correlations.csv) · [Excluded dates](research-portfolio-gaps.csv)

![Portfolio performance on a phone-sized viewport](portfolio-mobile.jpg)

## Verification

- [Static controls](buttons.csv) matched 126 of 126 HTML buttons on eight pages to a real click in a passing run. [Combined log](clicks.csv) lists recorded outputs in sequence. Repeated clicks and 3,820 individual rankings count toward the 5,625 total. Blank output cells indicate no separately logged text before the next action. The original group files include checks, input changes, downloads, navigation and viewport measurements.
- [Optimizer](optimizer.csv) tested invalid parameter lists, minimum trades, training dates and saved strategy transfers. [Portfolio](portfolio.csv) covered all six removal positions, non-100% weights, save/load, the date boundary and a separate portfolio halt on 24 December 2025. The 1% halt froze that example after 12 trades at 98.03.
- [Backtester](backtest.csv), [pagination](pagination.csv), [imports](imports.csv), [public feeds](public.csv), [Quant Lab](quant.csv), [246 signal dates](signals.csv), [Kraken](kraken.csv), [study](study.csv), [gold](gold.csv), [rankings](rankings.csv), [guide](guide.csv) and [navigation](navigation.csv).
- [Monitor](monitor.csv), [recovery](recovery.csv), [paper history](drill-6-history.csv), [stale ledger](ledger.csv) and [healthy heartbeat](heartbeat.csv).
- [Automated test output](tests.txt) includes a masked temporary database path. [Package verification](ZIP-test.txt) used a fresh extraction and reran both backtests, the paper replay and recovery drill. Browser groups ran during development. The final source package includes 106 files, including the added unit tests. Download sizes and file counts in earlier browser logs reflect those builds.
- Coverage describes tested controls and workflows in Chromium. It does not certify every input combination, browser, device or live broker connection.
