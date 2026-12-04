# Alert audit, 4 December 2026

Covers every alert and daily cycle from 30 November to 3 December 2026: 87 alerts (80 end-of-day, 7 live) and 4 cycles.
The 4 December cycle had not run yet. All queries ran on a copy of the database. No verdicts were written and nothing was changed.
**The priorities below are suggestions for your review, not verdicts.**

## Result

| | Alerts |
|---|---|
| Numbers match ✅ | 81 |
| Small mismatch ⚠️ | 4 |
| Wrong ❌ | 2 |
| Suggested priority: high / medium / low | 17 / 12 / 58 |

- **Most alerts are correct arithmetic about ordinary events.** All 20 alerts from 30 November come from one market-wide event. Most bulk-deal alerts are firms that trade dozens of stocks in and out every day.
- **The AI anomaly models have not scored a single stock in any of the 4 cycles.** Every end-of-day alert comes from a fixed rule alone.

## Alerts worth my review first

The numbers are correct and I found no innocent explanation. This is not evidence of manipulation.

**Bulk deals** (13 alerts). The percentage is the part of the day's volume that the client both bought and sold. Private individuals are not named here; the names are in the alerts.

| Stock | Date | Clients without an explanation | Price that day | Volume vs 20-day median | Surveillance list |
|---|---|---|---|---|---|
| MARKOLINES | 2026-12-03 | Vistaar Trading Service Private Limited 33.7% | +2.4% | 1.2× | — |
| SMCGLOBAL | 2026-12-01 | Arihant Capital Markets Limited 31.8% | +0.2% | 9.1× | — |
| SHRINGARMS | 2026-12-03 | Arihant Capital Markets Limited 27.0% | +2.5% | 6.2× | — |
| NECCLTD | 2026-12-01 | an individual / HUF client 24.6% | +2.4% | 6.4× | ASM |
| MARKOLINES | 2026-12-01 | Vistaar Trading Service Private Limited 23.8%; Hi-Klass Trading And Investment Limited 20.5% | +2.9% | 1.9× | — |
| ELITECON | 2026-12-02 | Prijal Tradefin LLP 20.0% | -4.9% | 4.8× | ASM |
| GOYALALUM | 2026-12-02 | Vkr Commercial LLP 18.3% | +0.4% | 199.4× | ASM |
| HUBTOWN | 2026-12-01 | Arihant Capital Markets Limited 17.5% | +2.8% | 11.0× | — |
| HUBTOWN | 2026-12-03 | Arihant Capital Markets Limited 12.1% | +1.7% | 9.6× | — |
| HUBTOWN | 2026-12-02 | Arihant Capital Markets Limited 10.9% | +9.5% | 23.8× | — |
| SHALPAINTS | 2026-12-01 | Sankalp  Finance 7.6%; Bullpulse Marketedge Private Limited 6.5%; Hjs Securities Private Limited 6.5% | +1.3% | 26.0× | — |
| SHALPAINTS | 2026-12-02 | Acme Capital Market Limited 4.7%; Bullpulse Marketedge Private Limited 4.4%; an individual / HUF client 3.9%; Sankalp  Finance 3.9% | +1.2% | 15.6× | — |
| SURAKSHA | 2026-12-03 | F3 Advisors Private Limited 3.7%; Mansi Share And Stock Broking Private Limited 2.6% | -8.6% | 263.7× | — |

**Repeated upper circuits** (4 alerts). No announcements found near these dates.

| Stock | Alert date | Circuits | Price band | Median turnover per day |
|---|---|---|---|---|
| SPELS | 2026-12-02 | 5 upper circuits: 2026-11-19, 2026-11-20, 2026-11-23, 2026-11-25, 2026-12-02 | 5% | ₹0.46 crore |
| A2ZINFRA | 2026-12-02 | 3 upper circuits: 2026-11-30, 2026-12-01, 2026-12-02 | 5% | ₹0.27 crore |
| BI | 2026-12-02 | 3 upper circuits: 2026-11-30, 2026-12-01, 2026-12-02 | 5% | ₹0.04 crore |
| SPELS | 2026-12-03 | 6 upper circuits: 2026-11-19, 2026-11-20, 2026-11-23, 2026-11-25, 2026-12-02, 2026-12-03 | 5% | ₹0.45 crore |

## Bugs found

1. **The anomaly models are not working.** All 4 briefings say "warming up" with 0 of about 2,790 instruments scored. The app started learning from zero on 30 November. The trained replay models were never offered for adoption, because the replay stopped in December 2024 and adoption needs a finished one. The app now has its own models, so adoption is blocked.
2. **"Promoted" means nothing yet.** The decisions follow the rules, but champion and challenger had identical scores every day, and the anomaly recall was 0.0 for both. The check cannot fail in this state.
3. **The end-of-day basis check compares prices from different times.** Since 3 August the cash close of F&O stocks is set in an auction, while futures trade until 15:40. On 30 November 107 of 218 F&O stocks crossed the 0.5% limit (15 to 48 on the 13 other days checked). Only 23 of the 107 still did the next day.
4. **The bulk-deal rule gives ordinary high-frequency trading the maximum score.** It took 53 of the 60 places on the case list from 1 to 3 December.
5. **Severity is too high.** The public-data rules say severity is capped at "high" (`public_common.py`), but `eod_alert_service.py` recalculates it. 54 bulk-deal and circuit alerts are "critical".
6. **A scan where every stock failed was recorded as successful.** On 3 December at 22:59 IST Fyers refused all 15 stocks (rate limit). The scan shows status "ok" and 0 failed.
7. **Bulk and block deals for 30 November are missing.** The file downloaded that evening still held the 27 November deals. The data gate said "ok".
8. **The NIFTY futures check almost never runs.** It was skipped in 29 of 31 scans because the futures price came back as 0.
9. **Sustained-volume alerts carry the wrong date.** MARUTI's run ended on 23 November and TATASTEEL's on 26 November; both alerts say 27 November.
10. **Circuit alerts fire after the streak is over.** ONIXSOLAR was flagged on 2 December, when it fell 4.5%. Its last circuit was 27 November.
11. **"Occurrences" is misleading on bulk-deal alerts.** It counts clients, not repeats (matches in 52 of 53 alerts), and the explanation names only one of them. VEEGALAND on 2 December has 20.
12. **20 basis alerts have no numbers in their explanation**, only "basis_distortion rule fired".
13. **Three alerts lost their "[TIER 3]" label** when they were updated: MARKOLINES (1 Dec), MOMSBELIEF and SURAKSHA (3 Dec).
14. **Scans count rejected detections as "updated".** Scans from 1 to 3 December report 1 updated alert, but no alert changed.
15. **The one-hour Diwali session (8 November) counts as a full day** in the live baselines, which makes them up to 5% too low. All the affected alerts would still have fired.
16. **The learned-baseline shadow log cannot show anything.** 54 checks, 0 disagreements, but no check had a learned baseline. It only covers indices, and baselines exist only for stocks.
17. **82 instruments in the live database are tagged `synthetic_demo`**, including all those behind the live alerts. BANKNIFTY and FINNIFTY exist twice.

**Checked and fine:** no synthetic alerts, no duplicate stock + pattern + day, no "?", "nan" or "None" in the text, and every event date is an NSE trading day. Live severities match the registry.

**Coverage gap:** there were no live scans during market hours on 1 and 3 December, and only three on 2 December.

## Daily cycles

| Date | Run at (IST) | Data gate | Signals | Cases | Decision | Reason |
|---|---|---|---|---|---|---|
| 30 Nov | 20:04 | ok (bulk deals missing) | 114: 107 basis, 7 circuit | 20 | promoted | no check failed |
| 1 Dec | 23:33 | ok | 112: 60 bulk, 45 basis, 7 circuit | 20 | promoted | no check failed |
| 2 Dec | 20:30 | ok | 115: 77 bulk, 29 basis, 9 circuit | 20 | promoted | no check failed |
| 3 Dec | 22:59 | ok | 96: 68 bulk, 17 basis, 11 circuit | 20 | promoted | no check failed |

20 cases is the daily limit, so it is always reached.

## All alerts

| # | Stock | Pattern | Severity, score | Event date | Source | Occurrences | Numbers | Innocent explanation found | Suggested priority |
|---|---|---|---|---|---|---|---|---|---|
| 1 | AXISBANK | volume_spike | medium 0.47 | 2026-11-20 | live_fyers | 20 | ✅ | partly: bank rally (NIFTY Bank +2.5% that day), one session before monthly expiry; no company news found | medium |
| 2 | NIFTY50 | option_pinning | medium 0.59 | 2026-11-30 | live_fyers | 13 | ⚠️ OI exact; spot 25,971.55 vs 26,030 implied by options (0.2%) | yes: eve of the weekly expiry at a round strike; NIFTY closed at 25,893 on expiry day, 107 points from the strike, so it did not pin | low |
| 3 | HCLTECH | price_anomaly | medium 0.59 | 2026-11-26 | live_fyers | 8 | ✅ | partly: IT rally (NIFTY IT +3.7% that day); no company news found within 3 days | medium |
| 4 | MARUTI | sustained_volume | medium 0.55 | 2026-11-27 | live_fyers | 8 | ❌ event date: volume run ended 2026-11-23, alert says 2026-11-27 | partly: auto rally (NIFTY Auto +4.4% on 19 Nov), price-increase notice on 22 Nov, monthly expiry 23 Nov | medium |
| 5 | TATASTEEL | volume_spike | high 0.69 | 2026-11-23 | live_fyers | 8 | ✅ | yes: Tata Steel announced an acquisition (stake in APL Apollo) and a business transfer on 22–23 Nov; the market also fell (NIFTY −1.75% on 23 Nov) | low |
| 6 | TATASTEEL | volume_spike | medium 0.57 | 2026-11-25 | live_fyers | 8 | ✅ | yes: Tata Steel announced an acquisition (stake in APL Apollo) and a business transfer on 22–23 Nov; the market also fell (NIFTY −1.75% on 23 Nov) | low |
| 7 | TATASTEEL | sustained_volume | high 0.80 | 2026-11-27 | live_fyers | 8 | ❌ event date: volume run ended 2026-11-26, alert says 2026-11-27 | yes: same 22–23 Nov acquisition news | low |
| 8 | AUBANK | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -3.12% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 9 | COFORGE | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -3.02% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged), and this stock was added to the index | low |
| 10 | FEDERALBNK | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.63% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 11 | GMRAIRPORT | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.56% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 12 | HEROMOTOCO | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.51% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 13 | ICICILIFE | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.58% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 14 | NATIONALUM | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.51% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 15 | NHPC | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -3.00% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 16 | POWERGRID | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -3.34% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 17 | PRESTIGE | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.61% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 18 | TECHM | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.53% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged); 1:1 bonus ex-date the same day | low |
| 19 | VMM | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.63% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 20 | WAAREEENER | basis_distortion | critical 1.00 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.77% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 21 | OIL | basis_distortion | critical 0.94 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.38% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 22 | LAURUSLABS | basis_distortion | critical 0.93 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.37% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 23 | MCX | basis_distortion | critical 0.93 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.36% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 24 | KAYNES | basis_distortion | critical 0.92 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.35% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 25 | PERSISTENT | basis_distortion | critical 0.92 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.33% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 26 | AUROPHARMA | basis_distortion | critical 0.90 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.30% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 27 | DIVISLAB | basis_distortion | critical 0.89 | 2026-11-30 | eod_daily | 1 | ✅ score; gap -2.27% | yes: MSCI index change at the 30 Nov close plus the separate closing auction (107 of 218 F&O stocks flagged) | low |
| 28 | AFCONS | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 3 | ✅ | yes, likely: all 3 clients trade many stocks in and out daily | low |
| 29 | BLEL | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 30 | DENTA | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 3 | ✅ | yes, likely: all 3 clients trade many stocks in and out daily | low |
| 31 | DHANBANK | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 10 | ✅ | yes, likely: all 10 clients trade many stocks in and out daily | low |
| 32 | HUBTOWN | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 1 | ✅ | no | high |
| 33 | KITEX | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 5 | ✅ | yes, likely: all 5 clients trade many stocks in and out daily | low |
| 34 | RATNAVEER | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 7 | ✅ | mostly: 6 of 7 clients trade many stocks in and out daily; on the ASM list | medium |
| 35 | SHALPAINTS | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 5 | ✅ | no | high |
| 36 | SMCGLOBAL | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 1 | ✅ | no | high |
| 37 | SYNCOMF | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 4 | ✅ | yes, likely: all 4 clients trade many stocks in and out daily | low |
| 38 | TEJASNET | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 3 | ✅ | yes, likely: all 3 clients trade many stocks in and out daily | low |
| 39 | VEEGALAND | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 4 | ✅ | yes, likely: all 4 clients trade many stocks in and out daily | low |
| 40 | DELTACORP | bulk_deal_roundtrip | critical 1.00 | 2026-12-01 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 41 | NECCLTD | bulk_deal_roundtrip | critical 0.99 | 2026-12-01 | eod_daily | 1 | ✅ | no; on the ASM list | high |
| 42 | DHAMPURSUG | bulk_deal_roundtrip | critical 0.99 | 2026-12-01 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 43 | MARKOLINES | bulk_deal_roundtrip | critical 0.99 | 2026-12-01 | eod_daily | 2 | ✅ | no | high |
| 44 | TEMPSENS | bulk_deal_roundtrip | critical 0.99 | 2026-12-01 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 45 | HMAAGRO | bulk_deal_roundtrip | critical 0.99 | 2026-12-01 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily; on the ASM list | low |
| 46 | HEGAM | bulk_deal_roundtrip | critical 0.99 | 2026-12-01 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 47 | BLSPOLY | bulk_deal_roundtrip | critical 0.97 | 2026-12-01 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 48 | ANDHRSUGAR | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 11 | ✅ | yes, likely: all 11 clients trade many stocks in and out daily | low |
| 49 | AONESTEELS | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 50 | DHANBANK | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 10 | ✅ | yes, likely: all 10 clients trade many stocks in and out daily | low |
| 51 | HEGAM | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 5 | ✅ | yes, likely: all 5 clients trade many stocks in and out daily | low |
| 52 | HUBTOWN | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 2 | ✅ | no | high |
| 53 | INDNIPPON | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 6 | ✅ | yes, likely: all 6 clients trade many stocks in and out daily | low |
| 54 | MOSCHIP | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 55 | SHALPAINTS | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 8 | ✅ | no | high |
| 56 | SYNCOMF | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 57 | VEEGALAND | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 20 | ✅ | mostly: 15 of 20 clients trade many stocks in and out daily | medium |
| 58 | GOYALALUM | bulk_deal_roundtrip | critical 1.00 | 2026-12-02 | eod_daily | 1 | ✅ | no; on the ASM list | high |
| 59 | RATNAVEER | bulk_deal_roundtrip | critical 0.94 | 2026-12-02 | eod_daily | 2 | ✅ | yes, likely: client trades many stocks in and out daily; on the ASM list | low |
| 60 | SPELS | circuit_streak | critical 0.88 | 2026-12-02 | eod_daily | 1 | ✅ | no | high |
| 61 | ELITECON | bulk_deal_roundtrip | critical 0.84 | 2026-12-02 | eod_daily | 1 | ✅ | no; on the ASM list | high |
| 62 | AQYLON | circuit_streak | high 0.78 | 2026-12-02 | eod_daily | 1 | ⚠️ last circuit was 2026-12-01 | partly: board meeting on 4 Dec; on the GSM list | medium |
| 63 | NGIL | bulk_deal_roundtrip | high 0.77 | 2026-12-02 | eod_daily | 1 | ✅ | partly: not a true round trip (sold almost twice what it bought) | medium |
| 64 | A2ZINFRA | circuit_streak | high 0.68 | 2026-12-02 | eod_daily | 1 | ✅ | no | high |
| 65 | BI | circuit_streak | high 0.68 | 2026-12-02 | eod_daily | 1 | ✅ | no | high |
| 66 | CRESTO | circuit_streak | high 0.68 | 2026-12-02 | eod_daily | 1 | ⚠️ last circuit was 2026-12-01 | no | medium |
| 67 | ONIXSOLAR | circuit_streak | high 0.68 | 2026-12-02 | eod_daily | 1 | ⚠️ last circuit was 2026-11-27 | no | medium |
| 68 | FOODLINK | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily; newly listed (2026-12-03) | low |
| 69 | HAPPSTMNDS | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 8 | ✅ | yes, likely: all 8 clients trade many stocks in and out daily | low |
| 70 | KECL | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 5 | ✅ | yes, likely: all 5 clients trade many stocks in and out daily | low |
| 71 | KITEX | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 7 | ✅ | yes, likely: all 7 clients trade many stocks in and out daily | low |
| 72 | MARSONS | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 73 | MCLOUD | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 74 | SHAKTIPUMP | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 11 | ✅ | yes, likely: all 11 clients trade many stocks in and out daily | low |
| 75 | SHALPAINTS | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 4 | ✅ | mostly: 3 of 4 clients trade many stocks in and out daily | medium |
| 76 | SKMEGGPROD | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 8 | ✅ | yes, likely: all 8 clients trade many stocks in and out daily | low |
| 77 | VEEGALAND | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 78 | KAYNES | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 1 | ✅ | likely: Graviton Research Capital LLP is a high-frequency trading firm, but this was 11% of the day's volume | medium |
| 79 | MOMSBELIEF | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 80 | MARKOLINES | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 1 | ✅ | no | high |
| 81 | CROMPTON | bulk_deal_roundtrip | critical 1.00 | 2026-12-03 | eod_daily | 1 | ✅ | likely: Graviton Research Capital LLP is a high-frequency trading firm, but this was 15% of the day's volume | medium |
| 82 | SHRINGARMS | bulk_deal_roundtrip | critical 0.99 | 2026-12-03 | eod_daily | 1 | ✅ | no | high |
| 83 | MANAKCOAT | bulk_deal_roundtrip | critical 0.99 | 2026-12-03 | eod_daily | 1 | ✅ | yes, likely: client trades many stocks in and out daily | low |
| 84 | SURAKSHA | bulk_deal_roundtrip | critical 0.99 | 2026-12-03 | eod_daily | 3 | ✅ | no | high |
| 85 | BLSPOLY | bulk_deal_roundtrip | critical 0.99 | 2026-12-03 | eod_daily | 2 | ✅ | yes, likely: all 2 clients trade many stocks in and out daily | low |
| 86 | SPELS | circuit_streak | critical 0.98 | 2026-12-03 | eod_daily | 1 | ✅ | no | high |
| 87 | HUBTOWN | bulk_deal_roundtrip | critical 0.97 | 2026-12-03 | eod_daily | 1 | ✅ | no | high |

## How I checked

- **End-of-day alerts:** recomputed from the stored NSE files without the detector code. Basis alerts have no values in their text, so I compared the score; 13 of the 20 scores are at the maximum of 1.0.
- **Live stock alerts:** no Fyers candles were recorded, so I used NSE's daily files. With the 8 November session included, the volume baselines match to within one share.
- **Option pinning:** open interest matches the stored snapshot exactly. The index price was not stored, so I estimated it from option prices.
- **Bulk deals:** a client counts as an everyday trader if it bought and sold at least 3 different stocks in the 4 days of data and stayed under 10% of the stock's volume. Five firms are treated as everyday traders from general knowledge (Graviton, IMC, Jump, QICAP, Share India). This is a judgement, not proof.
- **Context:** NSE corporate actions, board meetings, announcements, index closes, price bands and ASM/GSM lists. Announcements were checked within 3 days of each alert. F&O additions and removals were not checked.
- **30 November:** [MSCI changes effective at that day's close](https://www.angelone.in/news/market-updates/msci-november-2026-rejig-lic-adani-green-coforge-meesho-added), [NSE closing auction](https://www.nseindia.com/static/products-services/closing-auction-session), [futures trading until 15:40](https://www.tribuneindia.com/news/business/nse-revises-fo-trading-hours-from-aug-3-market-close-extended-to-340-pm/).

## After fixes

Added on 4 December 2026, after the 17 bugs were fixed. I replayed 30 November to 3 December through the real daily cycle in a throwaway database, with the models trained only on the days before each one. The live stock rules ran on NSE daily prices as of the 30 November scans. These alerts were not written to the live database.

| Rule | Alerts before | Alerts now | Why it changed |
|---|---|---|---|
| End-of-day basis | 20 | 0 | Removed as a rule. It stays an input to the anomaly models. |
| Bulk-deal round trip | 53 | 18 | Everyday traders are excluded; at most 6 places a day |
| Circuit streak | 7 | 13 | More places free on the list; only fresh streaks |
| Volume and delivery divergence | 0 | 24 | Needs the trained models |
| Anomaly models, no rule fired | 0 | 16 | Needs the trained models |
| Pump lifecycle | 0 | 14 | Needs the trained models |
| Volume spike (live) | 3 | 2 | AXISBANK drops just below the alert limit (0.445, limit 0.45) |
| Price anomaly (live) | 1 | 2 | New: TATASTEEL, 23 November |
| Sustained volume (live) | 2 | 2 | Same alerts, correct dates |
| Option pinning (live) | 1 | 1 (not re-run) | Rule unchanged |
| **Total** | **87** | **92** | |

The total is similar because the daily list still has 20 places. What changed is the mix: no pattern takes more than 6 places a day, and no end-of-day alert is "critical" (74 were).

| Day | Stocks scored by the anomaly models | Cases | Decision |
|---|---|---|---|
| 30 Nov | 2,747 (was 0) | 15 | promoted |
| 1 Dec | 2,757 (was 0) | 20 | promoted |
| 2 Dec | 2,758 (was 0) | 20 | promoted |
| 3 Dec | 2,760 (was 0) | 20 | promoted |

**Worth knowing**

- **Five of the 12 stocks from "review first" no longer make the list:** MARKOLINES, SMCGLOBAL, SHALPAINTS, HUBTOWN and SHRINGARMS. *(Corrected later on 4 December: an earlier version said they were capped because they are liquid. That was wrong.)* They are thinly traded and most score high, but other stocks ranked above them for the 6 daily places. SHRINGARMS, and HUBTOWN on 3 December, drop out because their one client counts as an everyday trader.
- **Correction, NGIL (alert 63):** it is a complete round trip. The client bought 213,329 shares over two days and sold exactly 213,329. The table above wrongly says it sold almost twice what it bought; it belongs under "review first".
- **The everyday-trader list is still thin.** Only 4 days of bulk deals are stored, and it needs 20. NSE refused access to older ones, so the 30 November deals stay missing.
- **The 22:59 scan on 3 December was manual.** "Scan now" was used three times in 36 seconds, which used up the Fyers limit. Nothing scans automatically at that hour.
- **NIFTY futures check:** the app asked for a contract that does not exist (`NIFTY50...` instead of `NIFTY26DECFUT`). No scan has run since the fix because today's Fyers login is missing. Each scan now records how many of the 3 index checks ran (System screen).
- **The learned-baseline shadow log is removed.** Its baselines came from the same invalid end-of-day basis.
- **Correction to bug 15 above:** AXISBANK would not have become an alert with the right baseline.

**Existing alerts in the live database** were corrected after a backup: 5 event dates, 78 severities, 53 client lists and 20 basis explanations. The date and severity changes are in each alert's history. 78 instruments were retagged and 2 duplicates merged. JSPL and VODAFONE keep the demo tag because they are in no stored NSE file.
