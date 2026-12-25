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
