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
