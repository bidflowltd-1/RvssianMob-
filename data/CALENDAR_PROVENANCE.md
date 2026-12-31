# USD / gold event calendar provenance

File: `data/usd_gold_events.csv`  
Coverage: December 2024 through November 2026  
Fields: scheduled **release timestamps only**. Actual, forecast, previous and revised prints are intentionally omitted so a backtest cannot look ahead into the published number.

## Sources

| Family | Source | Notes |
|---|---|---|
| CPI, NFP | TradingView public economic calendar (`economic-calendar.tradingview.com/events`, no API key), cross-checked against BLS 8:30 AM Eastern schedules for 2024, 2025 and 2026, including the 2025–2026 lapse-in-appropriations date changes | October 2025 CPI and NFP were cancelled; November 2025 CPI printed 18 Dec 2025 and NFP printed 16 Dec 2025 / 20 Nov 2025 |
| PPI | TradingView release timestamps at the BLS 8:30 AM Eastern slot | Gold-relevant inflation print |
| GDP | BEA `https://apps.bea.gov/API/signup/release_dates.json` (no key). December 2024 GDP from the TradingView timestamp matching BEA 8:30 AM ET | Includes advance, second and third estimates when BEA lists them |
| PCE | Same BEA JSON, series **Personal Income and Outlays** | December 2024 from TradingView matching BEA 8:30 AM ET |
| FOMC rate decision, minutes, press conference | Federal Reserve Board `https://www.federalreserve.gov/json/calendar.json` and the official FOMC calendar page | Statement 2:00 PM ET; press conference 2:30 PM ET; minutes 2:00 PM ET |
| Fed chair speeches and testimony | Federal Reserve Board calendar JSON, titles naming Chair Jerome H. Powell or Chairman Kevin Warsh | Uses the published clock time, converted from America/New_York to UTC |

November 2026 CPI (10 Nov 2026, 08:30 ET) was missing from the TradingView pull and was added from the BLS 2026 schedule.

Two TradingView rows used the wrong DST offset (07:30 ET instead of 08:30 ET) and were dropped: NFP 16 Dec 2025 and PPI 14 Jan 2026.

## Causality

A blackout uses the scheduled release time. The bot never reads the released figure. Live trading prefers a free calendar feed and falls back to this file, then to a fail-safe window described in `WALK_FORWARD.md`.

## FRED proxies

`data/fred_DTWEXBGS.csv` is the Federal Reserve nominal broad dollar index.  
`data/fred_DFII10.csv` is the 10-year TIPS real yield.  
Both were downloaded from `https://fred.stlouisfed.org/graph/fredgraph.csv?id=…` with no API key. Features use the previous available observation only.
