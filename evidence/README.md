# Strata • Phases 11 and 12

[Application code](https://github.com/Dragneel0069/strata-trading/tree/f40a33f3e452c0e88d45fa763496e286e2532973) · [Walk-forward video](walk.mp4) · [Risk video](risk.mp4) · [All clicks](clicks.csv) · [Button audit](buttons.csv) · [Workflows](runs.csv) · [Regression tests](tests.txt) · [Extracted ZIP run](ZIP-test.txt)

This evidence branch holds the results of Chromium runs on disposable installations. Open the application code link for the new features. Browser recordings were converted from WebM to H.264 at seven frames per second. The test harness used historical data, public market feeds and local paper fixtures. No live orders were sent.

## Phase 11 • Walk-forward optimization

[Full screenshot](walk.jpg) · [Drawdown](walk-risk.jpg) · [Phone layout](walk-mobile.jpg) · [Browser log](walk.csv) · [Test windows](research-walk-windows.csv) · [36 training scores](research-walk-rankings.csv)

The NIFTY run started with ₹100,000 and used the first 123 sessions of the five-minute archive as initial training. Four successive searches compared fast EMA lengths 3, 5 and 8 with slow lengths 13, 21 and 34. Each search used the highest net return on shared training dates, with a minimum of ten trades. All four selected 3/34. The test kept one continuous balance.

| Training through | Later test dates in 2026 | Trades / sessions | Net after costs |
| --- | --- | ---: | ---: |
| 22 Jun | 23 Jun – 4 Aug | 30 / 30 | ₹10,314.63 |
| 4 Aug | 5 Aug – 17 Sep | 31 / 31 | −₹13,371.86 |
| 17 Sep | 18 Sep – 3 Nov | 5 / 31 | ₹512.63 |
| 3 Nov | 4 Nov – 18 Dec | 10 / 31 | ₹23,447.04 |
| **Total** | **23 Jun – 18 Dec** | **76 / 123** | **₹20,902.44** |

**47 of the 123 later sessions lacked an entry price.** The last two windows are particularly sparse. The last window alone contributed more than the total profit. Maximum drawdown was 19.45%. The run included 36 calls and 40 puts with 33 profitable trades, ₹5,572.06 in modeled costs and 15:15 IST exits. The ending balance was ₹120,902.44.

[76 trades](research-walk-trades.csv) · [Daily balances](research-walk-daily.csv) · [Exclusions](research-walk-gaps.csv) · [Rolling XAU/USD run](rolling-gold.jpg)

The exclusions download separates 47 test gaps from 27 training exclusions. A date in an earlier test can also be part of a later training window. The additional rolling XAU/USD run used a 60% initial share and three test windows. It returned $72.32 over 104 included sessions, with 2.06% maximum drawdown.

![NIFTY results on a phone-sized viewport](walk-mobile.jpg)

## Phase 12 • Monte Carlo

[Recording](risk.mp4) · [Browser log](risk.csv) · [Cursor values](risk-hover.jpg) · [Mobile](risk-mobile.jpg) · [Short sample warning](short-sample.jpg)

Each simulation used 1,000 paths of 60 sessions, circular blocks of five included days, a starting index of 100 and seed 42. The threshold counted paths with at least 20% drawdown from a prior peak. Only depletion stopped a path. These frequencies reflect the observed sample and do not establish future probabilities.

| Input | Daily observations | Losing paths | Paths reaching 20% drawdown | Median return | 5th to 95th percentile return |
| --- | ---: | ---: | ---: | ---: | ---: |
| NIFTY walk-forward | 76 | 236 | 344 | 16.24% | −25.42% to 59.81% |
| Portfolio example | 235 | 490 | 175 | 0.37% | −20.87% to 23.79% |

- [NIFTY path outcomes](research-walk-risk-paths.csv) · [Daily percentiles](research-walk-risk-bands.csv) · [Chart](walk-simulations.jpg)
- [Portfolio path outcomes](research-portfolio-risk-paths.csv) · [Daily percentiles](research-portfolio-risk-bands.csv) · [Original portfolio weights](research-portfolio-allocations.csv) · [Daily index](research-portfolio-daily.csv) · [705 trades](research-portfolio-trades.csv)
- The portfolio combines 40% NIFTY EMA 5/13, 35% XAU/USD Donchian breakout and 25% EUR/USD RSI. It used 235 of 244 shared sessions, excluding nine missing-price dates. The simulation samples combined portfolio changes. Positions use fixed size with no compounding, currency conversion or broker margin model.

![Portfolio simulation](risk.jpg)

## Actual checks

- [133 static buttons on eight pages](buttons.csv) matched to recorded clicks. [5,662 clicks](clicks.csv) include repeats and all 3,820 gold ranking rows. The [21 workflows](runs.csv) recorded 64 downloads and 44 screenshots. Individual logs contain input changes, observed text, browser actions, viewport measurements and checks. Blank output cells indicate that no separate text was logged before the next action.
- [Optimizer](optimizer.csv) · [Walk-forward](walk.csv) · [Portfolio](portfolio.csv) · [Risk](risk.csv) · [All 20 gold presets](grids.csv) · [Gold results](gold-holdouts.csv)
- [Backtester](backtest.csv) · [Imports](imports.csv) · [Pagination](pagination.csv) · [Public feeds](public.csv) · [Kraken](kraken.csv) · [Study](study.csv) · [Gold](gold.csv) · [Rankings](rankings.csv) · [Guide](guide.csv) · [Quant Lab](quant.csv) · [246 signal dates](signals.csv)
- [Monitor](monitor.csv) · [Recovery drill](recovery.csv) · [Ledger](ledger.csv) · [Heartbeat](heartbeat.csv) · [Navigation](navigation.csv)
- [First unit test failure](first-failure.txt) used a ₹1,000 decline from a ₹100,001 peak, which is one paisa short of 1%. The original case and the exact threshold now have separate assertions. [All 184 tests passed](tests.txt) on rerun. The temporary database path was masked.
- [Clean extraction](ZIP-test.txt) verified the 109-file package, optimizer, portfolio, both new features, paper replay and recovery drill. Earlier browser logs record the package count when each workflow ran. The checks cover the recorded Chromium scenarios. Other browsers, arbitrary parameter combinations and live broker execution remain unverified.
