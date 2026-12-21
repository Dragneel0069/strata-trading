# Chromium evidence for Phases 13 and 14

The [implementation](https://github.com/Dragneel0069/strata-trading/tree/998b99610b0a964ce6cb391e931d819fd40167df) and this test evidence live on separate branches. Download [all logs and exported CSVs](./logs.zip?raw=true), [the complete click trail](./clicks.csv), [the button audit](./buttons.csv) or [workflow totals](./runs.csv).

25 workflows passed in local Chromium. The logs contain 5,710 clicks including 3,820 gold ranking buttons, 71 downloads and 56 screenshot actions. The audit matches all 158 static buttons across ten pages to observed clicks. The workflows also exercise generated controls, including 246 signal rows. Counts describe the tested paths and fixtures. Tests ran on disposable local servers across the development run. Earlier workflows were retained for unchanged pages. The affected optimizer grid and navigation were rerun.

| Workflow | Recording | Output |
| --- | --- | --- |
| Generated tape | [43s MP4](./flow.mp4?raw=true) | [Click log](./flow.csv) · [demo CSV](./strata-tape.csv) · [mobile](./flow-mobile.jpg) · [depth](./flow-liquidity.jpg) · [CVD](./flow-delta.jpg) · [broker offline](./flow-offline.jpg) |
| Public Kraken BTC/USD | [25s MP4](./live_tape.mp4?raw=true) | [Click log](./live_tape.csv) · [active](./kraken-tape.jpg) · [stopped and reopened](./kraken-stopped.jpg) |
| Synthetic NIFTY chain and futures depth | [32s MP4](./tape_fixture.mp4?raw=true) | [Click log](./tape_fixture.csv) · [Greeks](./nifty-greeks-2026-12-18.csv) · [depth](./fixture-depth.jpg) · [imported session](./fixture-import.jpg) |
| Gold ranking and optimizer | [Final row](./gold-last.jpg) | [Ranking clicks](./rankings.csv) · [20 holdouts](./gold-holdouts.csv) · [preset rerun](./grids.csv) |
| Regression tests | [197 Python tests](./tests.txt) | [Calculation checks](./javascript.txt) · [Extracted ZIP checks](./zip.txt) |

The [first volatility-squeeze search](./before-optimization.jpg) timed out at 45 seconds. Reusing the rolling mean and deviation across candidates let all 20 presets finish with the same timeout. The later button audit initially omitted the live tape log and then verified Stop against record 15 in live_tape.csv.

Kraken supplied public trades and sampled depth. The second capture grew from 501 to 506 events before stopping. The NIFTY fixture had 2,600 book events and no classified executions. Its 09:30:05 quote was excluded from the 09:30 close. Vantage and Kite used simulated adapters and disconnected browser checks. No signed-in broker access or real orders were used. No user recordings or database files are included. Screenshots below are selected captures from this run.

## Generated example

![Synthetic trade footprint](./flow-demo.jpg)

## Public Kraken recording

![Recorded trade footprint](./kraken-tape.jpg)

## Synthetic NIFTY session

![Replay import](./fixture-import.jpg)
