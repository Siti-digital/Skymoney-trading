# Experiment diary

One entry per test, including the failures. The number of tries is part of the evidence.

## 1. Vote by family (24 December 2026)

**Idea.** Ten of the 20 strategies follow trends, so one price move is counted up to ten times. Average inside each family first, then combine the four families (trend, reversion, flow, factor) equally.

**Rule, fixed before testing.** Inside a family, strategies keep today's track-record weights. Families count equally, apart from the existing trending/choppy tilt. A family with nothing to say abstains. Nothing else changes.

**Pass marks, fixed before testing.**

1. The combined score ranks the next 10 days' returns better (higher rank correlation) in at least two of three groups, and on average.
2. At the live 65% bar, the engine's Sharpe ratio improves in at least two of three groups, and on average.
3. The average improvement keeps its sign at 60% and 70%, and with double slippage.
4. The worst fall is not more than 3 points deeper on average.

All four are needed. Otherwise the engine stays as it is.

**Result: rejected. It passed one mark of four, and the engine was not changed.**

Four years to 23 December 2026, live swing plan, large 100, mid 150 and small 250. "Before" is today's voting, "after" is family voting.

| | Large | Mid | Small | Average change |
|---|---|---|---|---|
| Rank correlation with next 10 days | 0.006 → 0.010 | 0.021 → 0.010 | 0.020 → 0.018 | -0.003 |
| Return a year, 65% bar | 6.0% → 7.7% | 7.5% → 4.3% | 17.6% → 15.2% | -1.3 points |
| Sharpe, 65% bar | 0.03 → 0.15 | 0.14 → -0.05 | 0.61 → 0.53 | -0.05 |
| Sharpe, 60% bar | -0.14 → 0.12 | 0.17 → 0.11 | 0.53 → 0.51 | +0.06 |
| Sharpe, 70% bar | 0.16 → 0.04 | 0.26 → -0.03 | 0.39 → 0.39 | -0.14 |
| Sharpe, 65% bar, double slippage | -0.26 → -0.03 | 0.20 → -0.18 | 0.41 → -0.13 | -0.23 |
| Worst fall, 65% bar | -19.5% → -17.2% | -24.4% → -26.2% | -44.8% → -38.8% | 2.2 points shallower |

- Mark 1 failed: ranking improved in one group of three, and got worse on average.
- Mark 2 failed: Sharpe improved in one group of three, and got worse on average.
- Mark 3 failed: the sign flips at 60%.
- Mark 4 passed: falls were a little shallower on average.

The differences are within luck: resampling the daily returns puts the Sharpe change anywhere from about -0.7 to +0.6. So this does not prove family voting is worse, only that there is no reason to switch.

**Lesson.** Both methods rank stocks barely better than chance (t-values 1.5 or lower; about 2 is the usual minimum). Rearranging the same votes is unlikely to fix that. Better signals matter more than better voting.

## 2. Momentum instead of the engine's votes (24 December 2026)

**Idea.** In the last four years a plain momentum rule beat the engine in all three groups. That is why it is being tested, so those four years cannot be the evidence. The verdict comes only from older years, 2008 to 2022, which have not been looked at.

**Rules, fixed before testing.** There are two tries, and no settings will be tuned.

- **A, plain.** Once a month, hold the 20 stocks that rose most over the past 12 months, leaving out the latest month. Equal amounts. This is the rule already in the backtest.
- **B, with a market guard.** The same, but hold cash after any monthly check where the NIFTY 50 fund closed below its 200-day average. Cash earns nothing.

**Groups at the time.** From 2018, AMFI's official size lists. Before that no such lists exist, so companies are ranked by the median value traded each day over the past six months: 1-100, 101-250 and 251-500. Companies that later vanished are included.

**Pass marks for each rule, fixed before testing, on 2008 to 2022.**

1. Sharpe is higher than the same group held equally in at least two of three groups, and on average.
2. With slippage tripled to 0.30%, the average yearly return still beats both the held group and the NIFTY 50 fund.
3. The average yearly return beats the held group in both parts: 2008-2017 and 2018-2022.
4. The worst fall is not more than 10 points deeper than the held group's, on average.
5. Sharpe beats today's engine on average over the same years.

All five are needed.

**Result: A passed all five marks. B failed three and is rejected.** Rule A was then added to the app as a TEST-only page for small and mid caps. The engine's own votes are unchanged.

January 2008 to December 2022, after charges, slippage and dividends. Each cell is return a year / Sharpe / worst fall.

| | Large | Mid | Small | Average |
|---|---|---|---|---|
| **A, plain momentum** | 4.6% / 0.06 / -78% | 11.1% / 0.29 / -74% | 18.6% / 0.55 / -79% | 11.4% / 0.30 / -77% |
| B, with market guard | 1.6% / -0.13 / -51% | 6.4% / 0.08 / -54% | 14.0% / 0.43 / -46% | 7.3% / 0.13 / -50% |
| Today's engine | 2.4% / -0.17 / -41% | 5.5% / 0.02 / -51% | 11.6% / 0.35 / -56% | 6.5% / 0.07 / -49% |
| Same group, held | 5.6% / 0.08 / -70% | 7.1% / 0.13 / -70% | 5.4% / 0.06 / -77% | 6.0% / 0.09 / -72% |
| NIFTY 50 fund | 8.4% / 0.18 / -58% | same | same | 8.4% / 0.18 / -58% |

| Mark | A | B |
|---|---|---|
| 1. Sharpe beats holding | Pass: mid and small, not large | Fail: small only |
| 2. Return with 0.30% slippage beats holding (5.7%) and NIFTY (8.4%) | Pass: 9.8% | Fail: 5.9% |
| 3. Return beats holding in both parts | Pass: 7.6% v 4.9%, then 19.5% v 8.2% | Fail: 2.6% v 8.2% in 2018-2022 |
| 4. Fall at most 10 points deeper than holding | Pass: 4.6 deeper | Pass |
| 5. Sharpe beats the engine | Pass | Pass |

**How far to trust it.**

- Only the small-cap lead is clear: better than holding in 99% of resampled histories. Mid caps 83%, large caps 39%, which is no evidence at all.
- The small-cap lead is not a few bad prices: it is spread over 585 companies, and trimming the best and worst 2% of picks moves the monthly average only from 1.98% to 1.84%.
- The fall is severe. In 2008 A lost 70% to 75%. A passed mark 4 only because holding the same shares fell almost as far.
- Tax on short-term gains is not included, and A trades every month. Some fast-rising small shares hit their daily limit and cannot be bought at the open.
- Before 2018 the groups are ranked by trading value, not size. Companies no longer on NSE have no dividends in the data. The NIFTY fund's own few payouts are also missing, so its figure is slightly low.
- About 60 Yahoo histories disagreed with NSE's daily files and were replaced by NSE's. Splits and demergers were inferred from opening gaps, so a few real overnight crashes may have been smoothed over.

**Lesson.** Momentum earns its place in small caps, probably in mid caps, and not in large caps. A simple market switch reduces the falls but misses the rebounds.

## 3. Trade less often (25 December 2026)

**Idea.** The engine holds a share for about 15 days, and costs take roughly 5% to 6% a year. Trading less should keep more of that money, if the signals still say anything useful over longer times.

**Rules, fixed before testing.** There are three tries, and no settings will be tuned.

- **A, positional.** Today's engine and 65% bar, but with the live plan for 2 to 6 months: wider stops, further targets, up to 120 days.
- **B, patient.** Once a month, rank the group by the average buy share of the last 20 days. Hold the top 20 (at most a fifth of the group) in equal amounts. Keep a share until its average falls below the middle of the group, then replace it. No stops, targets or time limit.
- **C, pickier.** Today's swing plan, but buy only at a 75% bar instead of 65%.

**Choosing.** On 2008 to 2017 only, the rule with the highest average Sharpe over large 100, mid 150 and small 250 goes forward. If none beats today's engine there, the test ends.

**Pass marks for that one rule, fixed before testing, on 2018 to 2026.**

1. Sharpe beats today's engine in at least two of three groups, and on average.
2. Costs a year are at most half of today's engine's, on average.
3. With double slippage, the average yearly return still beats both the same group held and the NIFTY 50 fund.
4. The worst fall is not deeper than the held group's, on average.

All four are needed. The results of today's engine, holding and momentum in these years were already known when this was written. The results of A, B and C were not.

**Result: rejected under the pass marks. A went forward and passed three marks of four. The app was not changed.** A is clearly better than today's engine, but it did not beat simply holding.

Each cell is return a year / Sharpe / worst fall, after charges, slippage and dividends.

Choosing, January 2008 to December 2017:

| | Large | Mid | Small | Average | Costs a year |
|---|---|---|---|---|---|
| Today's engine | 3.0% / -0.11 / -38% | -1.0% / -0.35 / -54% | 14.8% / 0.53 / -46% | 5.6% / 0.02 / -46% | 6.5% |
| **A, positional** | 8.3% / 0.19 / -21% | 10.2% / 0.37 / -30% | 14.9% / 0.85 / -25% | 11.1% / 0.47 / -25% | 1.4% |
| B, patient | 5.8% / 0.08 / -64% | 13.9% / 0.43 / -66% | 18.6% / 0.68 / -70% | 12.8% / 0.40 / -66% | 1.0% |
| C, pickier | 2.4% / -0.20 / -40% | 2.2% / -0.17 / -53% | 16.6% / 0.65 / -37% | 7.1% / 0.09 / -43% | 6.0% |
| Same group, held | 3.4% / 0.02 / -70% | 5.6% / 0.09 / -70% | 4.2% / 0.01 / -77% | 4.4% / 0.04 / -72% | 0.7% |
| NIFTY 50 fund | 6.0% / 0.08 / -58% | same | same | 6.0% / 0.08 / -58% | |

The check, January 2018 to December 2026:

| | Large | Mid | Small | Average | Costs a year |
|---|---|---|---|---|---|
| Today's engine | 5.3% / -0.01 / -26% | 6.2% / 0.07 / -29% | 6.1% / 0.07 / -55% | 5.9% / 0.04 / -36% | 6.5% |
| **A, positional** | 10.1% / 0.32 / -16% | 10.7% / 0.38 / -28% | 12.4% / 0.54 / -22% | 11.1% / 0.41 / -22% | 1.6% |
| Same group, held | 11.2% / 0.34 / -42% | 11.8% / 0.36 / -48% | 10.0% / 0.26 / -63% | 11.0% / 0.32 / -51% | 0.5% |
| NIFTY 50 fund | 11.7% / 0.39 / -36% | same | same | 11.7% / 0.39 / -36% | |
| Plain momentum | 8.4% / 0.19 / -39% | 22.3% / 0.75 / -42% | 27.2% / 0.86 / -39% | 19.3% / 0.60 / -40% | 1.5% |

| Mark | A |
|---|---|
| 1. Sharpe beats today's engine | Pass: all three groups |
| 2. Costs at most half | Pass: 1.6% v 6.5% |
| 3. Return with double slippage beats holding (10.8%) and NIFTY (11.7%) | **Fail: 10.2%** |
| 4. Worst fall not deeper than holding | Pass: 22% v 51% |

**How far to trust it.**

- The lead over today's engine is unlikely to be luck: resampling puts the Sharpe gain between 0.09 and 0.63 nine times in ten, and it appeared in both periods.
- The lead over holding is not proven: A's Sharpe was higher in only 66% of resampled histories. In 2023 to 2026 alone, holding made more (15.0% v 11.8%).
- A had about 68% of the money invested, and idle cash earns nothing in the test. That explains part of both the smaller falls and the missed return.
- Tax on gains is not included. A sells within a year, so it would pay more tax than holding.
- Every share gets the 2 to 6 month plan here. The live screen gives that plan only to companies with strong accounts, which cannot be tested without old accounts.
- Long tests restart every four or five years, which closes all trades.
- B was not checked on the recent years, so it is still an untested idea there.

**Lesson.** Most of the engine's weakness was cost. Longer holds fix that and keep falls small, but the votes still do not pick shares well enough to beat an index fund on return.

**Afterwards.** The owner chose to make the 2 to 6 month plan the default for average companies anyway, because it clearly beats the swing plan it replaces. That is a choice made after a failed mark, not a pass. ETFs, weak companies and companies without reliable accounts keep their shorter plans, and the Backtest page now starts on the positional plan.

**Correction, later the same day.** One false price rise (Adani Enterprises, June 2015, see test 5) was in the large cap column for 2008 to 2017. Repaired, A is 9.5% / 0.28 / -21%, today's engine 2.7% / -0.13 / -38%, and the held group 3.3% / 0.02 / -70%. The check years, the choice and the verdict do not change. Test 2 used the same prices. One such day could add at most about 1% a year to the large cap column of 2008 to 2017 there, which is too little to change its marks.

## 4. Are the "Hits target first" percentages true? (25 December 2026)

**Question.** The screen says, for example, "Hits target first 35%". Do about 35 of 100 such plans really reach their target before their stop?

**Method, fixed before testing.** Every 42 trading days from 2008 to 2026, take every company that was in its group then. Work out the plan with only what was known that evening, using the live code and 1,200 futures, for the four styles and the new exact periods up to one year. Then follow the real prices for the plan's full time. If one day touches both levels, the stop counts, as in the simulation. Plans whose time had not run out by the end of a stretch are left out.

**Pass marks, on 2018 to 2026.**

1. For each holding time, the average promised chance is within 3 points of what really happened.
2. Sorted into bands of 10 points, bands with a higher promise really do hit more often, and every band with at least 300 plans is within 5 points.

**If a mark fails.** One correction may be tried: a plain table of promised against real chances, learned from 2008 to 2017 only. It is kept only if 2018 to 2026 then passes mark 1.

Five-year plans cannot be checked. There have been fewer than four separate five-year spells since 2008.

**Result: true up to about six weeks, too cautious for longer plans. Mark 1 failed, mark 2 passed, and the correction was tried and rejected. The app was not changed.**

Chance of hitting the target first, on 329,240 plans from 2018 to 2026:

| Hold | Promised | Really happened | Gap | Gap after the correction |
|---|---|---|---|---|
| Intraday, 1 day | 13.3% | 13.6% | +0.4 | -1.4 |
| 4 days | 22.7% | 24.7% | +1.9 | -0.4 |
| 1 week | 24.1% | 26.4% | +2.3 | +0.2 |
| 2 weeks, short swing | 27.3% | 29.5% | +2.3 | +1.9 |
| 1 month | 30.3% | 32.0% | +1.7 | +1.5 |
| Swing | 31.3% | 33.6% | +2.3 | +2.4 |
| 3 months | 32.5% | 36.2% | **+3.7** | **+4.2** |
| 6 months, positional | 33.8% | 38.1% | **+4.3** | **+3.6** |
| 9 months | 34.1% | 39.8% | **+5.7** | **+4.6** |
| 1 year | 34.0% | 40.1% | **+6.1** | **+4.8** |

| Promised between | Plans | Promised | Really happened |
|---|---|---|---|
| 0% and 10% | 30,311 | 7.0% | 11.2% |
| 10% and 20% | 60,828 | 15.0% | 18.5% |
| 20% and 30% | 82,756 | 25.4% | 29.8% |
| 30% and 40% | 119,601 | 34.9% | 37.6% |
| 40% and 50% | 35,450 | 42.6% | 39.6% |

**How far to trust it.**

- The gaps are on the careful side: long plans reached their target more often than promised. These were good years for Indian shares. In 2008 to 2017 the 1-year promise was only 3 points low, so the extra should not be expected every time.
- Promises above 40% were 3 to 4 points too high in both periods. A plan that says 45% is not much better than one that says 35%.
- Plans overlap in time and all follow the same market, so 329,240 plans are far fewer independent tests than they look.
- The average result after costs rises with the holding time: about -0.5% for a day, -0.1% for a month, +2.7% for 6 months and +5.9% for a year. Much of that is the market itself rising. A year ties up the money twelve times longer than a month.

## 5. A different holding time for each section (25 December 2026)

**Idea, from the owner.** Trade large caps less and mid caps more, so each section gets the holding time that suits it.

**Rules, fixed before testing.** Today's engine and 65% bar, trying seven ways to hold in each section: up to 2 weeks, up to 6 weeks (swing), 3 months, 6 months (today's default), 9 months, 1 year, and "patient" from test 3 (monthly top 20 with no stops). For each section, the way with the best Sharpe in 2008 to 2017 is chosen. That is 21 tries.

**Pass marks, on 2018 to 2026.** The chosen mix is compared with today's 6 months for every section.

1. The average Sharpe is higher, and it is higher in at least two thirds of the sections whose holding time changed.
2. With double slippage, the average yearly return is still higher.
3. The worst fall is not more than 5 points deeper on average.

All three are needed. Some results for 2018 to 2026 (swing, 6 months, holding) were already known when this was written, so those years are not fully fresh. ETFs are looked at separately, chosen on 2014 to 2018 and checked on 2019 to 2026, because few existed earlier and today's list leaves out those that closed.

**Result: passed. Large caps keep 6 months, mid caps go to 9 months, small caps go to 3 months. The gain is small and not certain, so the owner decides. The app was not changed. For ETFs the choice failed, so they stay as they are.**

Each cell is return a year / Sharpe / worst fall, after charges, slippage and dividends.

Choosing, January 2008 to December 2017:

| | Large | Mid | Small |
|---|---|---|---|
| Up to 2 weeks | -4.8% / -0.63 / -57% | -9.6% / -0.76 / -74% | -3.2% / -0.42 / -53% |
| Swing, 6 weeks | 2.7% / -0.13 / -38% | -1.0% / -0.35 / -54% | 14.8% / 0.53 / -46% |
| 3 months | 3.3% / -0.12 / -42% | 13.3% / 0.51 / -30% | **20.0% / 0.98 / -34%** |
| 6 months, today | **9.5% / 0.28 / -21%** | 10.2% / 0.37 / -30% | 14.9% / 0.85 / -25% |
| 9 months | 7.3% / 0.12 / -25% | **12.0% / 0.59 / -22%** | 11.2% / 0.56 / -21% |
| 1 year | 5.8% / -0.03 / -21% | 10.8% / 0.50 / -21% | 11.2% / 0.62 / -16% |
| Patient, monthly | 5.8% / 0.08 / -64% | 13.9% / 0.43 / -66% | 18.6% / 0.68 / -70% |
| Same group, held | 3.3% / 0.02 / -70% | 5.6% / 0.09 / -70% | 4.2% / 0.01 / -77% |

The check, January 2018 to December 2026:

| | Large | Mid | Small |
|---|---|---|---|
| Up to 2 weeks | 0.3% / -0.49 / -26% | -9.5% / -0.92 / -61% | -12.0% / -0.86 / -74% |
| Swing, 6 weeks | 5.3% / -0.01 / -26% | 6.2% / 0.07 / -29% | 6.1% / 0.07 / -55% |
| 3 months | 8.4% / 0.19 / -25% | 15.2% / 0.60 / -27% | **15.1% / 0.60 / -28%** |
| 6 months, today | **10.1% / 0.32 / -16%** | 10.7% / 0.37 / -28% | 12.4% / 0.54 / -22% |
| 9 months | 9.6% / 0.31 / -16% | **12.1% / 0.56 / -15%** | 11.8% / 0.55 / -17% |
| 1 year | 5.9% / -0.01 / -20% | 7.7% / 0.16 / -15% | 11.3% / 0.55 / -20% |
| Patient, monthly | 14.5% / 0.52 / -32% | 16.3% / 0.58 / -33% | 21.0% / 0.77 / -35% |
| Same group, held | 11.1% / 0.33 / -42% | 11.7% / 0.36 / -48% | 10.0% / 0.26 / -63% |

| Mark | 6, 9 and 3 months | 6 months everywhere |
|---|---|---|
| 1. Average Sharpe, and higher where changed | Pass: 0.49, higher in both | 0.41 |
| 2. Return with double slippage | Pass: 11.3% | 10.1% |
| 3. Worst fall, average | Pass: 20% | 22% |

**How far to trust it.**

- The gain is about 1.4% a year, and resampling puts it between -1.0% and +3.9% nine times in ten. It was above zero in 83% of resampled histories. The Sharpe gain was above zero in 78%.
- Against simply holding the same shares, the mix returned 12.4% v 11.0% a year. That lead showed in only 62% of resampled histories. The smaller fall is the solid part: 20% v 51%.
- For small caps, 3 months returned more than 6 but also fell further (28% v 22%), and its Sharpe lead showed in only 60% of resampled histories.
- For mid caps the owner's idea of trading more had something in it: 3 months returned the most of the plans in the check, but 9 months was chosen on the earlier years and had about the same Sharpe with a much smaller fall.
- Patient made the most in all three groups in the check, but it was not the choice of the earlier years, because it fell 64% to 70% in 2008. Picking it now would be choosing with the answer in hand.
- Holding for two weeks or less lost money in five of six cells.

**ETFs**, chosen on 2014 to 2018, checked on 2019 to 2026:

| | Choosing | The check |
|---|---|---|
| Swing, 6 weeks, as on the live screen | -1.2% / -2.53 / -8% | 19.3% / 1.04 / -13% |
| 3 months | -1.5% / -2.02 / -13% | 19.2% / 1.21 / -10% |
| 6 months, the Backtest page's default | -1.1% / -1.86 / -9% | 19.5% / 1.29 / -11% |
| 9 months | -0.2% / -1.74 / -9% | 17.5% / 1.21 / -12% |
| 1 year | 0.4% / -1.63 / -9% | 14.1% / 0.85 / -10% |
| Patient, monthly (chosen) | 4.2% / -0.14 / -20% | 11.7% / 0.39 / -27% |
| Same ETFs, held | 10.1% / 0.37 / -18% | 14.7% / 0.68 / -25% |

The chosen rule did far worse than both 6 months and swing in the check, so ETFs do not change. The live screen suggests swings for them and the Backtest page starts on 6 months. The two made about the same. Trading ETFs beat holding them in the check but lost badly to it in the years before, when few ETFs traded enough. The list is also today's, so ETFs that closed are missing. These results are weak evidence either way.

**A fault found on the way.** Yahoo shows some ETFs ten or a hundred times too low on scattered days. The backtest repaired the false falls but not the false rises, so each such day became a huge profit. The first ETF run showed holding at 65% a year. False rises are now repaired too, and the ETF tables above are from the repaired prices. Among companies it touched one share while it was in a group, Adani Enterprises in June 2015, so large caps for 2013 to 2017 were run again. No choice changed.

**Afterwards.** The owner approved the mix on 25 December 2026. The live screens now suggest 6, 9 and 3 months for strong and average companies in the large, mid and small cap sections, and the plan for that period must pay after costs before the signal can be BUY. The Backtest page starts on the same periods. Settings can change them or go back to a period picked for each share. Weak and unknown companies keep their short trades, and ETFs, penny stocks and new arrivals are unchanged. Two things differ from the test: it gave every company the section's period, whatever its accounts, and its small cap group was the 250 companies after the mid caps, while the live section goes on to the smallest.

**A check made after approval: most of the gain was luck.** While building this, each time limit was moved by up to 10% on 2018 to 2026. Nobody would expect 180 days to behave differently from 189, so a real advantage should survive it.

| | Limits tried, trading days | Return a year | Sharpe | Worst fall |
|---|---|---|---|---|
| Mid caps, 6 months | 114, **120**, 126, 132 | 10.7%, **10.7%**, 9.9%, 10.5% | average 0.36 | average -23% |
| Mid caps, 9 months | 170, 180, **189**, 198, 208 | 11.9%, 7.6%, **12.1%**, 8.3%, 7.3% | average 0.32 | average -19% |
| Small caps, 6 months | 114, **120**, 126, 132 | 10.4%, **12.4%**, 13.8%, 12.8% | average 0.54 | average -21% |
| Small caps, 3 months | 57, 60, **63**, 66, 69 | 13.1%, 8.9%, **15.1%**, 16.7%, 17.0% | average 0.54 | average -32% |

The limits in bold are the ones that were tested. For large caps, 126 days made 8.7% a year against 10.1% for 120.

- **Mid caps:** 189 days was the best of five neighbours. On average 9 months made 9.5% a year, less than the 10.4% of 6 months. The pass above does not hold up.
- **Small caps:** 3 months made more on average (14.1% v 12.4%), but with the same Sharpe and falls 11 points deeper. It is more risk for more return, not a better plan.
- **6 months against swing:** this still stands. Every 6 month limit in every section made 8.7% or more, against 5% to 6% for swing.

**Lesson.** One result can move by 5 to 8 points a year for no reason at all, because a few trades end on different days. The 21-day resampling did not show this, because it shuffles the results of one set of trades. From now on a rule is judged by the average of close neighbours, not by one setting.

**Final decision.** On seeing this, the owner put every section back on 6 months. Settings can still change it.

## 6. Short selling for one day (25 December 2026)

**Idea.** NSE's cash market allows a short sale only if it is bought back the same day. Can falling shares be shorted at the open and bought back by the close for a profit after costs?

**Rules, fixed before testing.** Signals from the evening before, sell at the next open, buy back at the close. Costs are Zerodha's intraday charges on Rs 50,000 plus 0.10% slippage on each side. Three tries.

- **S1, steady fall.** Close below its 20-day average, that below the 50-day average, both lower than ten days ago, and at least 30% of the last 20 days' movement was in one direction, down.
- **S2, votes.** The engine's score is in the lowest tenth of the group that day.
- **S3, both.**

The rule with the best average result after costs in 2008 to 2017 goes forward.

**Pass marks, on 2018 to 2026.**

1. The average trade makes money after costs in at least two of three groups, with a t-value of 2 or more over all days together.
2. It beats shorting every share in the group on the same days.

The owner has asked for SELL signals whatever this shows. If the test fails, the screen must say so.

**Result: rejected. S3 went forward, failed mark 1 and passed mark 2. The SELL signal stays, as the owner asked, and the screen says that such trades lost money.**

Average result of one trade after costs. Costs take 0.31% of each trade.

| | Large | Mid | Small | All days, t-value |
|---|---|---|---|---|
| Choosing, 2008-2017: S1 | -0.05% | +0.05% | +0.14% | 1.8 |
| S2 | -0.07% | +0.06% | +0.18% | 2.7 |
| **S3** | -0.01% | +0.10% | +0.23% | 3.8 |
| Every share shorted | -0.16% | -0.11% | -0.06% | -3.6 |
| **The check, 2018-2026: S3** | -0.22% | -0.09% | -0.04% | -2.8 |
| Every share shorted | -0.21% | -0.17% | -0.11% | -7.2 |

| Mark | S3 |
|---|---|
| 1. Makes money after costs in two of three groups | **Fail: loses in all three** |
| 2. Beats shorting every share on the same days | Pass: -0.08% v -0.15% a day |

**How far to trust it.**

- It is 45,581 trades over 2,173 days, so the loss is not bad luck.
- The falling shares did keep falling a little during the day, by 0.09% to 0.27%. Costs are bigger than that.
- Leaving out shares that are hard to trade makes it worse (-0.11% a day). The gain that looked best in 2008 to 2017 came mostly from shares too thinly traded to short safely.
- The test holds from open to close. The live plan adds a stop loss and a target, which were not tested.

**Lesson.** A steady fall is a good reason not to buy. It is not enough of an edge to pay for a same-day trade.

**The yellow AVOID mark.** It marks shares whose last 60 days led nowhere (net move at most 15% of all movement) and that crossed their 20-day average at least 10 times. The two limits were set only so that it marks about one share in seven. On 2008 to 2017 the engine's votes were right just as often on those shares as on the rest (52% each), so the mark describes a messy recent chart. It does not predict more surprises.

## 7. Does watching all day help? The live bot (25 December 2026)

**Idea, from the owner.** A bot that stays on during market hours and keeps saying buy, sell or hold. It runs the same 20 strategies, with today's unfinished price as the newest day, instead of once a night.

**The bot's rules, fixed before testing.** Every minute the votes are worked out again. They count only when a 15-minute candle closes: 65% or more is a BUY, below 35% ends a holding. Stops, targets and the 6 month plan are today's. Two versions:

- **B1.** One candle close is enough.
- **B2.** Two candle closes in a row must agree.

**Method.** Real 15-minute candles from Upstox, January 2025 to December 2026. The shares are the 60 busiest companies of the mid cap list that was in force on 1 January 2025, so none is chosen for what it did later. A signal is traded at the open of the next candle, with the same charges and slippage as every other test. The volume of an unfinished day is scaled up by the usual share of a day's trading done by that time. The comparison is the same engine deciding at night and trading at the next open. Each result is the average of four time limits (114, 120, 126 and 132 days), as test 5 taught.

**Choosing.** The version with the better average return in 2025 is used in the app.

**Pass marks for it, on 2026.**

1. Its average return is not more than 2 points below the nightly engine's. The bot need not be better, but it must not cost money.
2. It changes its signal less than half as often as votes read every 15 minutes without any rule.

Two years and 60 shares cannot prove a profit. This test can only show harm, and how nervous the bot is.

**Results**, each the average of the four time limits, with the lowest and highest in brackets:

| | 2025 | 2026 | Worst fall, 2025 and 2026 | Trades in two years | Signal changes, per share and day |
|---|---|---|---|---|---|
| Nightly engine | -5.4% (-6.4 to -4.7) | 2.9% (1.4 to 4.5) | -22%, -13% | 95 | |
| B1, one close | **0.3%** (-3.6 to 3.8) | **-0.4%** (-2.9 to 3.6) | -23%, -13% | 104 | 0.21 |
| B2, two closes | -2.5% (-4.4 to -1.3) | 6.2% (4.0 to 7.9) | -24%, -12% | 101 | 0.12 |
| Votes read with no rule | | | | | 0.59 |
| The 60 shares, held equally | 3.9% | -2.4% | | | |

**Verdict: B1 is chosen, and it fails the first mark.** It won 2025, but in 2026 it made 3.3 points less than the nightly engine, and the limit was 2. It passes the second mark: it changes its signal about a third as often as votes with no rule.

B2 did better in 2026. It is not used, because picking it now would mean choosing with the answers in sight. Over both years all three made about nothing (-1.3%, -0.1% and 1.9% a year), and four nearly identical time limits differ by up to 7 points in one year. So this does not show that watching all day earns more or less than deciding at night.

**What was built.** The owner saw these results and chose a bot that only shows signals. It makes no trades, not even virtual ones. It uses B1's rules: a Buy at 65%, then Hold, then Sell at the stop, at the target, when the time is over, or below 35%. The page shows Buy or Hold until that Sell, and Sell for the rest of that day.

**The signals on their own.** The same replay without an account, following every Buy in all 60 shares with the 120-day limit. This was measured after the test above, so it describes the past and picks nothing:

| | |
|---|---|
| Buys | 439, of which 29% ended higher |
| Average result, before costs | -0.2% (2025: -0.7%, 2026: 0.2%) |
| Ended at the target | 71, on average 25.0% higher |
| Ended at the stop | 48, on average 11.6% lower |
| Ended because votes fell below 35% | 317, on average 4.3% lower |
| Ended by the time limit | 3 |
| Changes of the word, per share and day | 0.06 (the plain words Buy, Watch and Avoid: 0.55) |

A few big winners pay for many small losses, and together they come to about nothing. The Live bot page says so.

**Checks.** The replay's nightly version was compared with the app's own backtest on the same shares, which gave -4.2% and 1.9%. The votes in the replay were compared with full runs of the engine, and were within 0.15 points.

## 8. A full check of the maths, with fifteen quant books (27 December 2026)

**Question.** Are there mistakes in the maths of the engine, and would other methods from the books earn more?

**Mistakes found, by arithmetic alone.**

| Where | Mistake |
|---|---|
| Simulated futures | A jumpy share got a free profit that grew with its jumpiness. Costs were taken about seven times on a 6 month plan. Past days were not equally likely to be drawn. Today's nervousness was assumed to last for the whole plan |
| Live scan | The votes learned only from today's list, which is mostly past winners |
| Company health | A shrinking profit could score higher than a growing one, and a loss could remove a penalty. Missing interest counted as perfect |
| Real stop orders | The lowest selling price was 1% below the stop, so a fast fall could jump past it with nothing sold |
| Chance it is skill | It allowed for 21 tries. About 200 were made |

**Method.** The app's own backtest code, the companies of the time, 2008 to 2017 to choose and 2018 to 2026 to judge. Every rule and pass mark was written down before its results were seen. Each version was judged on the average of six settings (60, 65 and 70% bars, with 10 and 15 places), not on its best one. A version passes when its Sharpe beats the old engine in at least two of three groups in both periods, and its worst fall is not more than 5 points deeper.

2018 to 2026 had been looked at in earlier tests, so it is not perfectly fresh.

**Ideas that failed, and were not built.**

- Monthly top 20 by four long-term scores, alone, with a trend rule, and with less money in nervous markets
- Machine learning, two kinds. Neither ranked shares better than a plain average of four scores
- Leaving out the five weakest strategies, or keeping only the six long-trend ones
- Letting the four scores decide which Buy comes first
- No selling when votes fall below 35%. This was worse in both periods, so that exit stays
- Skipping shares that move like those already held. No effect
- No new purchases while the NIFTY 50 is below its 200-day average. It passed at 200 days, but not at 150 and 250

**What passed.** The repaired futures, together with normal market growth of 10% a year for every share. The app as finally built was then run again:

| | Large | Mid | Small |
|---|---|---|---|
| 2008 to 2017, old engine | 9.6% / 0.26 / -24% | 13.5% / 0.54 / -32% | 19.1% / 1.03 / -29% |
| 2008 to 2017, **as built** | 9.0% / 0.23 / -29% | 14.8% / 0.64 / -30% | 22.4% / 1.23 / -32% |
| 2018 to 2026, old engine | 8.6% / 0.20 / -23% | 11.0% / 0.34 / -25% | 17.0% / 0.75 / -23% |
| 2018 to 2026, **as built** | 7.9% / 0.14 / -26% | 12.7% / 0.47 / -22% | 17.7% / 0.80 / -27% |
| 2018 to 2026, as built, double slippage | 7.4% | 11.3% | 14.7% |

Each cell is return a year / Sharpe / worst fall, before income tax.

**After income tax.** One setting (65%, 10 places), so the first column differs a little from the table above. Tax is 20.8% on shares held up to a year, paid every March, with losses carried forward.

| | Before tax | After tax | After tax, idle cash earning 6% |
|---|---|---|---|
| Large, 2008 to 2017 | 9.5% | 7.6% | 9.0% |
| Large, 2018 to 2026 | 8.6% | 6.9% | 7.5% |
| Mid, 2008 to 2017 | 13.7% | 11.0% | 12.7% |
| Mid, 2018 to 2026 | 12.0% | 9.6% | 11.0% |
| Small, 2008 to 2017 | 18.5% | 14.9% | 16.8% |
| Small, 2018 to 2026 | 15.3% | 12.3% | 14.1% |

A NIFTY 50 fund made about 11.7% a year from 2018 to 2026, and about 10.7% after tax when sold once at the end.

**Are the chances on the screen true now?** Test 4 again, with the repaired futures: 88,499 plans from 2018 to 2026, for large caps, mid caps and a sample of small caps.

| Hold | Target first: promised | Really | Stop first: promised | Really | Average result: promised | Really |
|---|---|---|---|---|---|---|
| 4 days | 23.3% | 24.3% | 31.6% | 36.0% | -0.4% | -0.4% |
| 1 week | 24.8% | 26.3% | 33.6% | 37.0% | -0.3% | -0.3% |
| 2 weeks | 28.5% | 28.8% | 41.3% | 42.9% | -0.3% | -0.3% |
| 1 month | 32.2% | 31.6% | 46.9% | 49.1% | -0.1% | -0.2% |
| 3 months | 35.2% | 34.0% | 49.2% | 48.7% | 0.7% | 0.9% |
| 6 months | 36.6% | 36.3% | 49.5% | 48.3% | 1.9% | 2.3% |
| 9 months | 36.7% | 37.8% | 48.7% | 47.5% | 3.2% | 4.3% |
| 1 year | 36.3% | 37.7% | 48.2% | 47.2% | 4.5% | 5.9% |

The target chance is within 1.5 points for every holding time. Before the repair it was up to 6 points out. One weak spot is left: promises below 10% came true 15 times in 100. For periods of a week or less, the stop is hit 3 to 4 points more often than promised.

**Learning from the companies of the time.** With today's list only, the engine believed its strongest votes led the average share by 0.15 to 0.49% over 10 days. With the companies that were really in the group, the lead is 0.35 to 0.77%, but the average share itself did worse. For small caps the votes change by 9 points on average, for large and mid caps by 2 to 3.

**Company health.** On 371 saved companies, 48 scores change and 6 verdicts change. None goes up.

**How far the account fell.** The scorecard's limits come from here. Over the six settings and 19 years, the account was more than 20% below its best on 6 to 9 days in 100, in 3 to 5 separate spells. It was more than 30% below on about 1 day in 100.

**How many tries.** Tests 1 to 7 and the rounds of this one add up to roughly 150 to 200 versions of the rules. The app now uses 200. With 21 tries, luck alone was expected to give a best result 1.9 spreads above average. With 200 it is 2.8.

**How far to trust it.**

- The gain over the old engine is about 0.9 points a year, and luck alone could explain it. The repairs were made because the old maths was wrong, not because they earn more.
- Large caps got slightly worse. After tax, large caps stay well behind a NIFTY 50 fund.
- Market growth of 10% a year is an assumption. In a bad ten years it is too high, and the promises will be too.
- No more versions will be tried on these years. They have been used too often to prove anything new. The live scorecard is the next real test.

**Lesson.** The promises are now honest, and that is the main gain. More clever rules did not earn more.

## 9. Does the fair value panel predict anything? (28 December 2026)

**Asked:** would the panel's verdicts a year ago have told us how shares did in 2026?

**Done:** 447 companies whose accounts were already saved, valued with accounts to March 2025 and the price of 26 December 2025, then followed for a year.

| Verdict | Shares | Middle result | Average result |
|---|---|---|---|
| Undervalued | 21 | -5% | +1% |
| Fairly valued | 39 | +12% | +15% |
| Overvalued | 146 | +1% | +17% |
| Cannot say | 241 | +3% | +20% |

**Found:** no sign that it predicts. Cheaper shares even did slightly worse (rank correlation -0.10, and luck alone gives about 0.14 either way).

**Limits:** one year only, companies that still exist today, and accounts as they read now. That is too little to say that value never works, and enough to keep the panel away from the signals.

**Also learned:** the future-cash method is strict. It puts the middle company at about a third of its price, so of 216 companies that got a verdict, 145 came out overvalued. After a first try gave even lower values, growth was allowed to move towards 10% a year, to match what the simulated futures assume. It was not adjusted any further.

## 10. Do shares keep moving after company results? (28 December 2026)

**Idea.** All 20 strategies look at prices. A company's quarterly results are new information, and studies in many countries found that shares keep drifting for weeks in the direction of a surprise.

**Data.** The day of each results meeting comes from the board meeting lists in NSE's daily files. They cover every company of the time, including those that later vanished. Free sources do not give the reported profits of vanished companies, so the surprise is measured by the market itself: the share's move from the close before the meeting day to the close after it, less the average move of its group, divided by how much the share normally moves in two days. Call this the reaction. It is known at the close of the day after the meeting, and nothing is bought before the next morning. It counts for 60 trading days or until the next results.

**First look, 2010 to 2017 only.** Buy on the morning after the reaction is known and hold 60 trading days. If the fifth with the best reactions does not beat the fifth with the worst by an amount that luck explains less than 1 time in 40 (t above 2), averaged over large, mid and small, the test ends there.

**Rules, fixed before testing.** There are three tries, and no settings will be tuned.

- **A, a vote.** The reaction becomes a 21st strategy. Its weight is learned like the others. Its score is the reaction divided by 3, kept between -1 and 1.
- **B, a veto.** The engine as it is, but it does not buy a share whose latest reaction is below -1.
- **C, on its own.** Once a month, hold in equal amounts the 20 shares with the best reactions among those that still count.

**Choosing.** A and B run on the app's own backtest with six settings (60, 65 and 70% bars, 10 and 15 places), and only the average counts. C is averaged over 15, 20 and 30 shares. On 2008 to 2017, the rule with the biggest gain in average Sharpe goes forward: A and B against today's engine, C against plain momentum. If none gains, the test ends.

**Pass marks for that one rule, fixed before testing, on 2018 to 2026.**

1. Average Sharpe is higher than what it is compared with, on average and in at least two of three groups.
2. With double slippage, the average yearly return is still higher.
3. The worst fall is not more than 5 points deeper on average.
4. Over all years together, the gain is above zero in at least 90% of resampled histories. Test 5 passed with 83%, and the gain turned out to be luck.
5. The gain is bigger than in at least 19 of 20 fake versions, where the reactions of each day are dealt out to the wrong companies.

All five are needed. The years 2018 to 2026 have been looked at in earlier tests, so they are not perfectly fresh.

**A side look that cannot pass anything.** Yahoo gives the profit per share reported and the profit expected, but only for companies that still exist, and nobody can tell when its old figures were written. The drift after its surprises will be shown for comparison only.

**Two gaps in the data, and what was decided before the results of the rules after 2017 were seen.** NSE's lists start in 2010, so every rule is compared from April 2010. In 2008 rule C would have sat in cash through the crash and looked clever for no reason. NSE's lists are also empty for March to December 2022 and unreadable for March and April 2018. For those months Yahoo's results days are used, which exist only for companies that still trade. The rule must pass the marks both with those days and without them.

**Result: rejected. B went forward and passed three marks of five. The app was not changed.** The drift after results is real, but the engine could not turn it into a gain that luck cannot explain.

**The first look passed.** Difference between the fifth with the best and the fifth with the worst reactions over the next 60 trading days, each less the average of its group and before costs. The later years were looked at only after the verdict.

| | Large | Mid | Small | Average |
|---|---|---|---|---|
| 2010 to 2017 | 0.9% (t 1.5) | 3.5% (t 4.0) | 4.7% (t 5.7) | 3.0% (t 5.8) |
| 2018 to 2026 | 0.5% (t 0.7) | 2.5% (t 3.3) | 5.9% (t 7.6) | 3.0% (t 6.0) |

Yahoo's profit surprises, for companies that still trade, show the same pattern: 0.9%, 3.8% and 5.0% in the earlier years, and 0.6%, 2.5% and 3.9% in the later ones.

**Choosing, April 2010 to December 2017.** Each cell is return a year / Sharpe / worst fall, after charges, slippage and dividends, averaged over the settings.

| | Large | Mid | Small | Average |
|---|---|---|---|---|
| Today's engine | 7.3% / 0.11 / -25% | 15.7% / 0.70 / -30% | 23.6% / 1.33 / -23% | 15.5% / 0.71 / -26% |
| A, a vote | 6.2% / 0.03 / -25% | 16.5% / 0.77 / -29% | 23.8% / 1.34 / -23% | 15.5% / 0.71 / -26% |
| **B, a veto** | 7.9% / 0.14 / -23% | 16.2% / 0.73 / -30% | 24.6% / 1.39 / -23% | 16.2% / 0.76 / -25% |
| Plain momentum | 10.8% / 0.29 / -30% | 16.8% / 0.53 / -44% | 26.9% / 0.90 / -37% | 18.2% / 0.57 / -37% |
| C, on its own | 3.8% / -0.04 / -41% | 14.0% / 0.43 / -42% | 31.6% / 1.21 / -48% | 16.5% / 0.53 / -44% |

**The check, January 2018 to December 2026.**

| | Large | Mid | Small | Average |
|---|---|---|---|---|
| Today's engine | 8.8% / 0.21 / -24% | 10.4% / 0.31 / -26% | 15.8% / 0.67 / -26% | 11.7% / 0.40 / -25% |
| **B, a veto** | 8.1% / 0.16 / -23% | 12.3% / 0.43 / -25% | 16.9% / 0.75 / -25% | 12.4% / 0.44 / -24% |

| Mark | B | B with 2022 left empty |
|---|---|---|
| 1. Sharpe, average and in two of three groups | Pass: +0.045, mid and small | Pass: +0.042, mid and small |
| 2. Return with double slippage (engine 9.8%) | **Fail: 9.7%** | Pass: 10.3% |
| 3. Worst fall | Pass: 1 point shallower | Pass: 1 point shallower |
| 4. Above zero in 90% of resampled histories | **Fail: 88%** | **Fail: 89%** |
| 5. Better than 19 of 20 fakes | Pass: 20 of 20 | not run |

**How far to trust it.**

- Both failures are narrow. The marks were written first so that a near miss stays a miss.
- Mark 2 uses one setting only, so it is a noisy mark. Mark 4 uses all six.
- The reaction is the market's opinion of the results, not the profit itself. A share that jumps for another reason on the same two days counts too.
- NSE's meeting day matches Yahoo's results day exactly in 66% of cases and within a day in 74%. Most of the rest are results that Yahoo does not have.
- In small caps, about 30% to 50% of the drift comes from bad results, and a falling share cannot be sold short for weeks in the Indian cash market. Buying alone gets about 3% in 60 days in small caps, before costs.
- The backtests ran on the graphics card with their own random futures, so the numbers for today's engine differ a little from test 8. All rules here used the same ones.
- C was not run after 2017, so those years are still unseen for it.

**Lesson.** Results carry real news for mid and small caps, and it lasts for weeks. Large caps absorb it at once. The engine buys few shares and holds them for months, so a veto probably changes too few trades to matter. That reason was not tested.

## 11. Buying small caps after good results (28 December 2026)

**Idea.** Test 10 found that the drift after results is strongest in small caps. Its rule C was dropped because it lost to plain momentum on the average of all three sections, but it was ahead in small caps from 2010 to 2017. It has never been run on later years.

**This is not a clean start.** Small caps were picked after seeing that the drift is strongest there, and the drift itself has been seen up to 2026. The return of the rule after 2017 has not. A pass here is weaker evidence than it looks.

**Rule, fixed before testing.** Small caps only. About once a month, hold in equal amounts the shares with the best positive reactions to results in the past 60 trading days. The result is the average of nine settings: 15, 20 or 30 shares, chosen again every 19, 21 or 23 trading days. Nothing will be tuned.

**Pass marks, fixed before testing, on 2018 to 2026.** Plain momentum is averaged over the same nine settings.

1. Sharpe is higher than plain momentum's, and higher than holding the same group.
2. With double slippage, the average yearly return is still higher than plain momentum's with double slippage, and than the NIFTY 50 fund.
3. The worst fall is not more than 5 points deeper than plain momentum's.
4. From April 2010 to 2026 together, the Sharpe gain over plain momentum is above zero in at least 90% of resampled histories.
5. Its Sharpe is higher than in at least 19 of 20 fake versions, where the reactions of each month are dealt out to the wrong companies.

All five are needed, and the first three both with Yahoo's results days for 2022 and without them.

**Side checks that cannot turn a fail into a pass:** leaving out moves over 40% in two days, which may be wrong prices, and not buying shares stuck at their daily limit all day.

The owner does not want another section with its own virtual money, so a pass would not lead to one.

**Result: rejected. It passed three marks of five. The app was not changed.** It earned far more than holding small caps, but not more than the plain momentum rule that is already in the app.

Each cell is return a year / Sharpe / worst fall, after charges, slippage and dividends, before income tax. The first four rows are the average of nine settings.

| Small caps | April 2010 to 2017, seen before | 2018 to 2026, the check | The check with double slippage |
|---|---|---|---|
| **Good results** | 29.1% / 1.12 / -49% | 24.7% / 0.87 / -42% | 23.4% |
| Good results, 2022 left empty | 29.1% / 1.12 / -49% | 23.1% / 0.81 / -42% | 21.9% |
| Plain momentum | 27.8% / 0.94 / -35% | 25.6% / 0.81 / -42% | 24.6% |
| Good results, no moves over 40% | 29.4% / 1.13 / -48% | 23.4% / 0.82 / -43% | |
| Good results, none stuck at the limit | 29.8% / 1.15 / -46% | 23.8% / 0.83 / -43% | |
| Same group, held | 10.2% / 0.28 / -55% | 10.0% / 0.26 / -62% | |
| NIFTY 50 fund | 9.8% / 0.27 / -27% | 10.7% / 0.32 / -36% | |

| Mark | Good results | With 2022 left empty |
|---|---|---|
| 1. Sharpe beats momentum and holding | Pass: 0.865 v 0.806 and 0.26 | Pass, by a hair: 0.807 v 0.806 |
| 2. Return with double slippage beats momentum (24.6%) and NIFTY (10.7%) | **Fail: 23.4%** | **Fail: 21.9%** |
| 3. Worst fall at most 5 points deeper than momentum's | Pass: 0.6 points deeper | Pass: 0.4 points deeper |
| 4. Above momentum in 90% of resampled histories | **Fail: 77%** | **Fail: 69%** |
| 5. Better than 19 of 20 fakes | Pass: 20 of 20, and the middle fake made 8.9% | not run |

**How far to trust it.**

- The effect is real: fakes made about as much as holding, and the true reactions made more than twice that. What is not shown is that it adds anything to momentum.
- The side checks take about 1 point a year off. They do not change the verdict.
- The two rules pick different shares, about 2 of 20 in common, but their accounts move together closely (0.84), because both hold small caps. In 2011 results lost 39% and momentum 27%.
- Mixing the two rules was not tested. It would be one more try on years that have now been used, so only a live record could prove it.
- Income tax is not included. Both rules sell within a year.

**Lesson.** Good results and momentum are probably two ways into the same thing: small caps that the market has started to like. The app already has the simpler one.

## 12. Do votes on short candles predict short moves? (28 December 2026)

**Idea, from the owner.** The strategies always read daily candles, whatever holding time was chosen. A share can fall for a day inside a good half-year. So the strategies should read the candles that belong to the holding time.

**What was built.** Six ranges, each judged on what followed over its own time: 1 day (15-minute candles), 5 days (30-minute), 2 weeks and 1 month (hourly), 3 months (half-day), and 6 months (daily, exactly the engine of tests 1 to 8).

**Method.** Yahoo's candles for today's 100 large and 150 mid caps: 60 trading days for the first two ranges, and January 2024 to December 2026 for the others. Votes at the close of each day, bought at the next open. Track records use only what was known by then. A Buy is 65% or more, a Sell is 35% or less. There were no pass marks: the owner asked for the ranges whatever this shows, and it was measured to know what to say on the screen.

| Range | Large: rose after a Buy | After a Sell | Mid: rose after a Buy | After a Sell |
|---|---|---|---|---|
| 1 day | 50.3% | 49.3% | 48.6% | 47.6% |
| 5 days | 56.5% | 53.0% | 54.9% | 50.5% |
| 2 weeks | 49.5% | 52.6% | 49.5% | 50.7% |
| 1 month | 51.7% | 54.6% | 51.5% | 52.7% |
| 3 months | 48.3% | 55.8% | 48.9% | 51.9% |

**Verdict: no sign that they predict.** Compared with the other shares on the same days, no Buy or Sell group did better or worse by more than luck allows (every t-value is between -1.5 and 0.8). The average 1-day Buy lost 0.14% in large and 0.22% in mid caps after same-day costs of 0.31%.

An earlier look compared candle sizes for each holding time, 5-minute ones included. None was clearly better, and 5-minute candles were the worst for one day.

**What the app does with it.** The short ranges show the mood of the moment. The screen says that they did not predict, and warns on every Buy that costs are expected to eat. At first the Automation, the live bot, the scorecard and the backtest used only the 6 month range. Since test 14 they follow the mood.

**How far to trust it.** 60 days is very little, and only 7 to 12 separate 5-day periods fit in it. Today's list was used for the past, which flatters every average but not the comparison between Buy and Sell.

## 13. Six repairs from the probability books (28 December 2026)

**What was wrong, and what was done.**

1. **Scorecard.** Losers finish before winners, so the first results always look bad. Now a promise is judged only when its whole time is over, the market's own surprise is taken off, and promises over the same days count as partly one event. Two shares are 0.08 alike once the market is taken off; 0.1 is used. On 319 make-believe scorecards with honest promises, cut from real prices, the old rule said "Pause" wrongly in 23.8% and the new one in 1.6%.
2. **Evidence.** Hit rates counted a hundred shares that fall together as a hundred proofs. Now shares are compared with the others on the same day, and evidence is counted in days.
3. **Weights** used one way of cutting the past into 10-day windows. Now they are the average of all ten ways. Over ten evenings a weight moved 0.73 on average before, and 0.05 now, on a scale of 0 to 2.
4. **Two strategies.** Statistical arbitrage voted on 72% of days on prices made of pure luck. With a test for a real return to fair value it is 9%. Kalman trend measured how noisy a share is from its first 60 days. Now it uses the latest 60.
5. **Time of day.** On short candles, volume and moves are compared with what is usual at that time of day.
6. **Same-day plans** no longer include the jump overnight, which a same-day trade never meets.

**Old against new.** Repairs 2 to 4 change the Longterm votes too. Average of six settings over the last four years, with costs:

| Section | Old: return a year | New | Old: worst fall | New |
|---|---|---|---|---|
| Large cap | 11.7% | 7.4% | -20.8% | -21.1% |
| Mid cap | 9.0% | 13.1% | -17.7% | -17.0% |
| Small cap | 13.8% | 14.9% | -19.8% | -21.7% |

Each repair alone moved a section by -2.0 to +1.8 points.

**Verdict: kept, because they remove errors, not because they earn more.** On average the return went from 11.5% to 11.8%, which is nothing. Large caps did worse, mid caps better, and moves of this size also come from changing a setting a little. How well the votes rank shares over the next 10 and 60 days did not change either.

## 14. Same-day trading, tested (28 December 2026)

**Method.** The Intraday backtest of the app: 15-minute candles of today's list, 44 trading days from 23 October to 28 December 2026. The strongest Buys of each evening are bought at 9:30 the next day and sold at the stop, the target or 3:15 pm. At most 10 a day, all taxes and fees, 0.1% slippage.

| Section | Engine | Average trade before costs | After costs | Double slippage | Same group, held |
|---|---|---|---|---|---|
| Large cap (100) | -11.6% | +0.02% | -0.26% | -19.0% | +10.2% |
| Mid cap (150) | -14.9% | -0.11% | -0.39% | -22.6% | +9.2% |
| Small cap (100) | -0.8% | +0.18% | -0.09% | -9.6% | +7.5% |

**Verdict: no sign of a profit.** Costs alone took 11% to 12% of the account in two months. All 20 strategies alone lost as well, in all three sections. Not one trade was expected to pay after costs by its own plan.

**What the app does with it.** The whole engine can work as a same-day trader, as the owner asked. It suggests such a trade for real money only when the plan is expected to pay after costs. With TEST money it suggests them anyway and says what they are expected to lose.

**How far to trust it.** 44 days is very little, and the market rose 11.7% in them. It shows clearly what the costs are. It cannot show what the votes are worth over years.

## 15. Shares locked at a daily limit (29 December 2026)

**Question.** Most shares may move only a set amount a day. At the lower limit nobody buys, so a stop loss does not help. For how many days should a Buy be refused after such a day?

**How often it happens.** Five years, companies of the time. Lower-limit days: 125 in large caps, 102 in mid caps, 592 in small caps. The chance that a small cap locks at the bottom again within the next 5 trading days:

| Days since the last lower lock | 1 | 2 to 3 | 4 to 5 | 6 to 10 | 11 to 20 | More than 60 |
|---|---|---|---|---|---|---|
| Chance | 55% | 30% | 24% | 14% | 11% | 0.2% |

**The backtest, old and new.** "Sales wait" means that a sale is not filled on a day when the share is locked at the bottom. "Full rule" also refuses a Buy for 5 trading days after a lower lock, and while a share is locked at the top. Return a year and worst fall, with ₹10 lakh.

| | Old | Sales wait | Full rule |
|---|---|---|---|
| Large, fixed stop and target | 5.1%, -30.6% | same | same |
| Mid, fixed stop and target | 7.8% | | 9.3% |
| Small, fixed stop and target | 15.8%, -35.3% | 10.2%, -42.6% | 20.9%, -38.6% |
| Mid, holding for months | 17.0%, -14.8% | same | same |
| Small, holding for months | 11.6%, -23.4% | 10.2%, -24.2% | 10.6%, -21.8% |

**Decision: 5 days after a lower lock. An upper lock counts only while it lasts.** Ten days (18.0%) and refusing for 5 days after an upper lock (17.3%) were not better in small caps.

**How far to trust it.** The old backtest was too kind: it sold on days when nobody was buying. The worst single trade in small caps was -42.6% once sales had to wait, and -15.7% with the full rule. That is the reason for the rule. The higher return with a fixed stop and target may well be luck, because holding for months showed no gain.

## 16. Starting money and more small caps (29 December 2026)

**Starting money.** A delivery sale pays a fixed fee, which weighs on small trades. Five years, holding for months:

| Starting money | Large: a year, worst fall, costs a year | Small: a year, worst fall, costs a year |
|---|---|---|
| ₹10,00,000 | 9.7%, -20.8%, 2.0% | 10.6%, -21.8%, 1.4% |
| ₹50,000 | 6.5%, -27.4%, 3.2% | 7.2%, -18.9%, 2.6% |
| ₹25,000 | 0.0%, -34.2%, 4.7% | 7.4%, -19.6%, 3.7% |
| ₹7,000 | 0.6%, -35.7%, 11.8% | -4.2%, -34.8%, 13.5% |

Very small accounts also cannot buy shares with a high price, so they hold something else than the engine wants.

**More small caps.** The strongest 10 of 250, 500 or 1,000 small caps, return a year and worst fall:

| | 250 | 500 | 1,000 |
|---|---|---|---|
| Companies of the time, fixed stop and target | 20.9%, -38.6% | 8.7%, -44.5% | not known |
| Companies of the time, holding for months | 10.6%, -21.8% | 10.2%, -21.2% | not known |
| Today's companies, fixed stop and target | 14.9%, -37.1% | 12.9%, -30.6% | 9.2%, -37.9% |
| Today's companies, holding for months | 17.7%, -18.2% | 6.1%, -23.4% | 8.3%, -18.3% |

The lists of the past hold 500 small caps, so 1,000 could be tested only with today's companies, which makes every number look too good.

**Verdict: no sign that analysing more companies helps.** The owner can still choose any number. The settings page says what the tests cover.

## 17. Short sales for the same day, with stop and target (29 December 2026)

**Method.** The Intraday backtest turned around. Shares with 65% Sell votes are sold at 9:30 and bought back at the stop, the target or 3:15 pm. 45 trading days from 23 October to 29 December 2026, today's lists.

| Section | Total | Trades | Average before costs | After costs |
|---|---|---|---|---|
| Large cap | -9.8% | 333 | +0.05% | -0.22% |
| Mid cap | -11.9% | 368 | +0.02% | -0.26% |
| Small cap | -9.9% | 381 | +0.04% | -0.23% |

With 75% Sell votes they lost 6.1%, 7.5% and 10.2%. Of the trades that were expected to pay by their own plan, large caps had none, 28 in mid caps lost 0.30% on average and 27 in small caps lost 0.09%.

**Verdict: they lose about what they cost, as in test 6 on 45,581 older cases.** So the automation suggests short sales only when asked, only in Intraday mood and only with TEST money. There is no way to send one with real money.

**How far to trust it.** 45 days is very little and the market rose in them, which is bad for short sales. The worst case, a share locked at its upper limit, can cost more than this test shows, because it leaves out the auction.

## 18. The zones of the speedometer (29 December 2026)

**Question.** Are 20% and 80% sensible borders for Strong Sell and Strong Buy? About four years of daily votes, companies of the time.

| | Large | Mid | Small |
|---|---|---|---|
| Share of days at 80% or more | 9.2% | 14.4% | 13.7% |
| Share of days below 20% | 5.9% | 9.3% | 9.1% |
| Next 60 days against the section, Strong Buy | +0.06% | +0.97% | +1.40% |
| The same, Buy (65 to 80%) | -0.21% | +0.25% | +0.71% |
| The same, Strong Sell | +1.52% | +0.11% | -0.68% |

These are before costs.

**Verdict: the borders stay, because both zones are neither rare nor common.** The leads are small and changed from one half of the time to the other: Strong Buy in large caps was +0.51% in one and -0.90% in the other. In large caps, shares in Strong Sell even did best. So the names describe the votes and promise nothing. The screen says so.

In the middle case 14 of 20 strategies take a side. Buys with fewer than 9 voices are under 0.5% of all cases and were not clearly worse, so there is no rule about them, only a note.

## 19. Can a same-day target be reached? (31 December 2026)

**Question, from the owner.** In TEST trades the target was hardly ever reached. Is it too far away?

**How far shares go in a day.** 527,000 share-days since December 2021, today's lists, measured from the opening price. One ATR is a share's usual daily swing, 2.5% to 3.5% of its price. It was reached on this many days:

| Distance above the open | 0.2 ATR | 0.3 | 0.45 | 0.65 | 0.9 | 1.2 |
|---|---|---|---|---|---|---|
| Large cap | 69% | 56% | 40% | 25% | 14% | 7% |
| Small cap | 68% | 55% | 40% | 26% | 15% | 8% |

**The engine's plans.** 15-minute candles of 498 shares, 47 trading days from 23 October to 31 December 2026. The strongest 10 Buys of each section are bought at 9:30 and sold at the stop, the target or 3:15 pm. Costs are 0.31%.

| Target, stop | Target reached | Stop reached | Ended above zero | Average after costs |
|---|---|---|---|---|
| Plan of today (on average 0.99 and 0.77 ATR) | 13% | 19% | 40% | -0.28% |
| 0.3 and 0.5 ATR | 50% | 25% | 54% | -0.29% |
| 0.45 and 0.5 ATR | 35% | 27% | 46% | -0.26% |
| 0.65 and 0.5 ATR | 20% | 28% | 42% | -0.24% |
| No target, stop 0.5 ATR | | 28% | 41% | -0.18% |

The engine promised 14.8% and got 12.9%, so its percentages are about right. On the same trades, the target of 0.45 ATR earned 0.02% more than today's plan, with an error of 0.05%, which is nothing. Short sales: 19% reached, 27% stopped, -0.31%.

**Why it is so far.** The costs are the same for every trade, so the plan with the widest stop loses least for each rupee risked. The target must be at least 1.1 times as far as the stop, and so it ends up a whole day's swing away.

**Verdict: the target is hard to reach, and a nearer one wins more often but does not earn more.** Every combination lost after costs, in both halves of the time and in all three sections.

**How far to trust it.** 47 days is little. How often a distance is reached rests on five years and is solid.

## 20. Same-day targets that are reached 1 time in 4 (31 December 2026)

**Wish, from the owner.** After test 19: bring the target nearer, so that it is reached in about 1 of 4 trades.

**What was tried.** A same-day plan needs a target that is reached first in at least 25% of its simulated futures. If a share has none, the plan with the best chance is taken. This holds for buys and short sales. Longer holds are unchanged.

**Method.** As in test 19: the strongest 10 Buys of each section, and shares with 65% Sell votes. 47 days, cut into two halves.

| | Target reached | First half, second half | Stop reached | Ended above zero | Average after costs |
|---|---|---|---|---|---|
| Buys, before | 13% | 15%, 11% | 19% | 40% | -0.28% |
| Buys, target at least 1.1 times the stop | 26% | 29%, 23% | 34% | 37% | -0.31% |
| **Buys, target at least 0.65 times the stop** | **26%** | 28%, 24% | 17% | 41% | -0.30% |
| Short sales, before | 19% | | 27% | 42% | -0.31% |
| **Short sales, new** | **26%** | 26%, 26% | 18% | 45% | -0.29% |

Four mixes of aim and smallest reward were compared, and three aims before that. A target that must stay farther than the stop pulls the stop closer as well. Then more trades are stopped, and fewer end above zero.

**Verdict: the wish was met, but it does not earn more. The owner took it back before it was released,** and chose the old targets with a trailing stop (test 21). The averages differ by less than their error of 0.13%. The target would lie 0.57 ATR away and the stop 0.83, so one stop costs about as much as one and a half targets bring.

**How far to trust it.** The plan promised 33% where 26% came true, because it counts the whole day and the trade begins at 9:30. 47 days is little.

## 21. A stop loss that follows the price (1 January 2027)

**Idea, from the owner.** Keep the target and the stop as they are, and let the stop follow a trade that goes well.

**What others found.** [Kaminski and Lo](https://dspace.mit.edu/handle/1721.1/114876) show that a stop lowers the average result if prices move at random, and can help if moves tend to go on. A [study of 25,997 American shares](https://www.cxoadvisory.com/technical-trading/trailing-stop-loss-effectiveness-for-stocks) from 1926 to 2016 found less risk and lower returns with trailing stops. These were read in summaries, not in full.

**The rule.** One R is the distance from the entry to the first stop. When a trade is 1 R in profit, the stop moves to 0.5 R behind the best price, and never back. Target and 3:15 pm still count. The stop follows only candles that are over.

**Same-day trades.** The trades of test 19: 1,301 Buys and 5,037 short sales on 47 days. "Difference" is against the fixed stop on the same trades, with its error.

| From, behind | Buys above zero | Difference | Shorts above zero | Difference |
|---|---|---|---|---|
| Fixed stop | 40.4% | | 41.5% | |
| At once, 0.5 R | 31.2% | -0.03% ± 0.07 | 34.2% | +0.03% ± 0.07 |
| 0.5 R, 0.5 R | 38.4% | -0.04% ± 0.04 | 41.7% | 0.00% ± 0.03 |
| **1 R, 0.5 R** | **42.1%** | -0.01% ± 0.03 | **44.2%** | -0.01% ± 0.02 |
| 1 R, 1 R | 40.3% | -0.01% ± 0.02 | 42.0% | -0.01% ± 0.02 |

**Longer holds.** Four years of daily candles, the companies of the time, up to 100 a section. The last column takes the same trades one by one.

| Plan | Fixed stop, a year | 1 R and 0.5 R, a year | Trades won | Same trades |
|---|---|---|---|---|
| Large, positional | 8.4% | 7.4% | 42% to 50% | -0.30% ± 0.86 |
| Mid, positional | 14.6% | 15.2% | 52% to 61% | -0.80% ± 1.02 |
| Small, positional | 10.4% | 15.3% | 44% to 59% | -1.53% ± 1.24 |
| Large, short swing | -10.4% | -11.2% | 42% to 46% | -0.04% ± 0.09 |
| Small, short swing | -15.5% | -18.1% | 42% to 45% | -0.08% ± 0.11 |

An account can gain while its trades lose a little, because money comes free sooner for the next trade. That depends on luck in which trade comes next, so the last column is the fairer one.

**Verdict: it wins more often, and does not earn more.** It turns some losers into small winners, and some big winners into small ones. It is on for same-day trades, where it costs next to nothing, and off for longer ones. Both can be changed in Settings and for each trade. TEST only: real orders keep their stop.

**How far to trust it.** Twelve same-day settings with a target and five longer ones were compared, so the best of them is partly luck. 47 days is little.

## 22. Holding on when the target comes early (1 January 2027)

**Idea, from the owner.** If the target is reached in the first half of the planned time, do not sell. Move the stop to the target, and let it follow the price from there.

**Same-day trades.** The trades of test 19 that reached their target before 12:22: 124 Buys and 412 short sales with 1-minute candles. The gain is against selling at the target, as a share of the price, with its error. The stop follows 0.5 R behind the best price.

| Where the stop goes | Buys | Shorts | Sold within 5 minutes |
|---|---|---|---|
| **At the target** | +0.10% ± 0.07 | +0.07% ± 0.04 | 82% and 87% |
| 0.1 R before it | +0.13% ± 0.16 | +0.06% ± 0.20 | 39% and 30% |
| 0.2 R before it | +0.24% ± 0.24 | +0.14% ± 0.22 | 14% and 12% |
| 0.5 R before it | +0.19% ± 0.24 | +0.14% ± 0.27 | 5% and 5% |

**Longer holds.** Four years of daily candles, about 40 early targets a row. A day that reached the target but closed below it counts as sold at the target. "Whole account" is a year, selling at the target against holding on.

| Plan | Same trades | Whole account |
|---|---|---|
| Large, six months | +1.31% ± 1.04 | 8.5% to 6.1% |
| Large, positional | +0.61% ± 0.66 | 8.4% to 6.9% |
| Mid, six months | +1.43% ± 1.10 | 13.0% to 13.3% |
| Mid, positional | +1.55% ± 1.59 | 14.6% to 17.4% |
| Small, positional | +0.39% ± 0.42 | 10.4% to 11.3% |

**Verdict: it helps a little and hardly ever costs anything.** With the stop at the target, the gain that was reached is kept. Most same-day trades are sold at once by the next small dip, and a few run on. With room before the target more trades run on, but over half of them end below it, and the gain is not certain. The rule is on, without room. Room can be set in Settings.

**How far to trust it.** Only about 1 trade in 10 reaches its target early, so the effect on all same-day trades is about 0.01%. The result is a little too kind: a dip within one minute, or within one day for longer holds, is not seen. The accounts differ in both directions, because holding on also keeps money from the next trade.

## 23. Unusual stops for small caps (1 January 2027)

**Idea, from the owner.** Small caps swing a lot. They dip below the stop and then run far past the target. Is there a different kind of trailing stop that survives this?

**Method, fixed before testing.** The 250 small caps of the time, the engine's own Buys, the 3 month plan. 28 ways to sell were tried on the same trades: 6,768 from 2008 to 2017 to choose, and 6,095 from 2018 to 2026 to judge. A way goes forward if it beats today's stop trade by trade, and if the account has a higher Sharpe (average of six settings) with a worst fall not more than 5 points deeper. At most three go forward. In the second period it must also win by more than its error, and survive double slippage.

**The owner is right about the dips.** Of the shares sold at the stop:

| | 2008 to 2017 | 2018 to 2026 |
|---|---|---|
| Closed above the stop again on the same day | 67% | 62% |
| Closed above it within 10 days | 83% | 84% |
| Reached the target in the planned time | 15% | 15% |
| Reached the target within 6 months | 36% | 35% |

NSE's own daily files show the same as Yahoo's prices, so these dips are not faults in the data.

**Results.** "Same trades" is the gain over today's stop, with its error. The account is return a year / Sharpe / worst fall.

| | Same trades, 2008-17 | Same trades, 2018-26 | Account, 2008-17 | Account, 2018-26 |
|---|---|---|---|---|
| Today's fixed stop | | | 22.0% / 1.04 / -47% | 20.7% / 0.84 / -31% |
| Today's trailing stop | -0.78% ± 0.50 | -0.69% ± 0.46 | 16.1% / 0.68 / -47% | 16.3% / 0.63 / -32% |
| **Closing stop** (sell next morning after one close below) | +0.59% ± 0.19 | +0.57% ± 0.24 | 25.2% / 1.22 / -46% | 24.4% / 1.03 / -27% |
| **Closing stop, emergency line at 2 R** | +0.50% ± 0.19 | +0.54% ± 0.24 | 25.4% / 1.24 / -46% | 24.4% / 1.04 / -29% |
| **Three closes below** | +0.61% ± 0.21 | +0.64% ± 0.33 | 25.6% / 1.27 / -44% | 24.2% / 1.01 / -30% |
| No stop at all | +0.65% ± 0.25 | +0.71% ± 0.41 | 25.1% / 1.22 / -47% | 25.3% / 1.04 / -31% |
| Buy it back when it recovers, 10 days | +0.03% ± 0.22 | +0.14% ± 0.22 | 19.2% / 0.85 / -49% | 15.9% / 0.59 / -37% |
| Only when weaker than other small caps | +0.51% ± 0.24 | +0.59% ± 0.37 | 24.3% / 1.17 / -47% | 23.5% / 0.98 / -31% |
| Only on a day of heavy trading | +0.49% ± 0.23 | +0.56% ± 0.35 | 24.6% / 1.18 / -46% | 23.3% / 0.97 / -32% |
| No target, 5 ATR behind the best price | +3.29% ± 1.53 | +2.76% ± 1.79 | 22.7% / 1.06 / -39% | 19.1% / 0.76 / -31% |
| No target, below the 50-day low | +8.32% ± 3.99 | +7.07% ± 4.87 | 21.4% / 0.93 / -44% | 20.3% / 0.75 / -34% |

**Verdict: the three closing stops passed.** The version with the emergency line is the one to use: it earned about the same and limits a crash. It beat today's stop in 17 of 19 years, and with double slippage (21.8% against 19.5% a year in 2018 to 2026). With the emergency line at 1.5 R or 3 R it also won. Letting shares run without a target earned much more a trade, but those trades hold money far longer, so the account did not gain.

**Tried afterwards, so weaker evidence.** All with the closing stop and the 2 R line.

| | Same trades, 2008-17 | Same trades, 2018-26 | Account, 2018-26 |
|---|---|---|---|
| With the hold-on after an early target | +0.85% ± 0.40 | +0.84% ± 0.31 | 24.0% / 1.00 / -29% |
| Trailing from 1.5 R, 1 R behind, on the close | +0.42% ± 0.19 | +0.40% ± 0.18 | 22.1% / 0.94 / -27% |
| Trailing from 1 R, 0.5 R behind, on the close | -0.04% ± 0.40 | -0.06% ± 0.32 | 21.2% / 0.90 / -30% |

Trailing itself adds nothing. Judging at the close is what helps.

**Same-day trades.** 3,675 small cap Buys on 47 days, judged at the end of each 15-minute candle: +0.01% ± 0.01. For shorts -0.02% ± 0.02. No use there.

**How far to trust it.** Fewer trades are stopped (23% against 31%), but each stopped one loses more: 12.4% against 11.3% on average. The stop itself does not earn anything here: having none did as well. It is there for the crash that the past did not show. Small cap accounts still fell 27% to 46% at worst. 2018 to 2026 had been used in earlier tests. Large and mid caps were not tested.

**Built** on 1 January 2027 for TEST trades, the automation's TEST trades and Backtest, with the emergency line at 2 R. New small cap trades kept longer than a day start with it. Penny stocks do not, because the tested group was the 250 small caps of the time and not the cheapest shares. The app's own backtest gives the same numbers as this test on the same trades. Real orders keep the usual stop: Zerodha sells at the first touch.
