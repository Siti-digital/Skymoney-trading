# Skymoney

A personal desktop trading engine for Indian markets. It reads company accounts first, then prices, and gives each stock a signal (Buy, Sell, Watch or Avoid) with an entry, target, stop loss and holding time. An AI model reviews each case: a local one through Ollama, or one of your choice with your own key. Nothing runs in the cloud unless you pick a cloud AI.

Personal use only. It is a decision aid, not investment advice, and it can lose money.

> **This is the `webserver` branch.** It runs on an Ubuntu computer that is always on, opens in a browser, and trades TEST money only. Start with [docs/SERVER.md](docs/SERVER.md). Everything below about POWER, Zerodha and the AI companies is about the desktop app on `main`.

## Start

| System | How |
|---|---|
| Windows 10 or 11 | [Download Skymoney.exe](https://github.com/Siti-digital/Skymoney-trading/raw/main/dist/Skymoney.exe) (about 70 MB) and run it. Nothing to install |
| Linux (x86-64) | [Download Skymoney-linux.sh](https://github.com/Siti-digital/Skymoney-trading/raw/main/dist/Skymoney-linux.sh), then `chmod +x Skymoney-linux.sh && ./Skymoney-linux.sh` as your normal user. The first run downloads about 300 MB once. If system libraries are missing, it prints the one `apt` command to run. Add `--add-to-menu` for a menu entry. |
| From source | Python 3.12, `pip install -r requirements.txt`, then `python -m skymoney` |

Windows may say "Windows protected your PC", because the file is not signed. If you trust this page, choose **More info**, then **Run anyway**. To check that your download is the file from here, run `Get-FileHash Skymoney.exe` in PowerShell and compare:

```
39F46C8A727179D092F67B0A6881CF9E2D254DA096CF5F5D3F63AA474A9AB665
```

### If you are testing it for the first time

- Stay in **TEST**, which uses pretend money and is on at every start. Orders fill only while the market is open, 9:15 am to 3:30 pm on trading days.
- It works without any account, with prices that are 15 minutes late. A free Upstox token in Settings makes them live.
- Your settings, keys and TEST account stay on your own computer. Nobody else's are in the download.
- Found something wrong? [Open an issue](https://github.com/Siti-digital/Skymoney-trading/issues) with what you did, what you expected and a screenshot. Anyone can read issues, so leave out API keys and your account details.

For AI reviews, start Ollama from Settings and pick a model (default `qwen3.5:4b`), or save an API key for Claude, GPT, Gemini, Grok, DeepSeek or OpenRouter. Everything else works without it. A cloud AI is sent public facts about the company you ask about, never your holdings or balance, and its maker bills you for each answer.

## The two modes

The switch is at the top right. Skymoney always starts in TEST.

- **TEST** trades with pretend money, ₹10,00,000 by default. Change the amount in Settings. Orders fill only during market hours, with Zerodha's charges and slippage taken off.
- **POWER** uses your real Zerodha account. Every order needs your confirmation, given at the order or by approving a suggested trade beforehand. Settings hold limits on order size, orders per day and daily loss, and there is a halt button.

## Closing the window

Closing the window does not stop Skymoney. It keeps running as an icon beside the Windows clock, so waiting orders, stop losses, the live bot and the automation go on. Click the icon to open it again. To stop everything, right-click the icon and choose **Quit Skymoney**. The computer must be on, awake and online. On Linux there is no such icon yet: closing the window stops Skymoney.

## Automation

The switch is beside TEST and POWER, and it starts off. When you turn it on, choose TEST, POWER or both. An account with less than ₹2,000 in cash is left out until it has more.

1. **9:00 pm.** It analyses the 500 biggest companies (100 large, 150 mid and 250 small caps), as the Analyse button does. In Settings you choose the sections and how many of each, up to all of them. If the computer was off, it catches up later, at the latest before trading starts.
2. **Suggestions.** Every share with a Buy goes through the checks first: company accounts, enough trading, length of history. Then the 10 strongest of each section are kept, and at most three new trades a day in each account are suggested, plus sales of holdings that the engine would sell. Both numbers are in Settings. The bell and a Windows notification tell you. The Automation page shows the reasons, risks, stop loss, target, quantity and the loss at the stop.
3. **You decide.** Approve or reject each one, in the bell or on the page. What you do not approve is never traded. After an approval the share opens on the right, with the approved quantity, stop loss and target already in the order form. You can leave it to the automation or place the order yourself. If you place it, the automation does not send it as well.
4. **9:30 am to 3:00 pm.** Each approved trade is checked again: price inside the approved range, cash, limits, and the order book. If something is wrong it waits, and if that does not change it is dropped for the day with the reason.
5. **3:35 pm.** A report of what was done and not done. Positions stay open, with their stop loss and target.

**Real money needs three things on the day itself:** POWER on, that day's Zerodha sign-in, and **Allow real orders** on the Automation page. That switch is off each time Skymoney starts. If one is missing, nothing is bought and the bell says so. Real orders are limit orders and go through the same checks as your own.

An approval counts for one version of a trade on one day. If anything in it changes, it has to be approved again. If Zerodha's answer to an order is lost, Skymoney looks the order up and does not send it twice. The AI writes comments only: it cannot change a number, approve a trade or place an order.

**What each section may use:**

| Section | TEST money | Real money |
|---|---|---|
| Large, mid and small caps | Yes | Yes, with your approval |
| ETFs | Yes | Only after you allow it in Settings |
| Penny stocks and new arrivals | Yes | Never |
| Bonds and mutual funds (Longterm mood) | Yes, filled at the next official price | Never. Buy these yourself in Kite or Coin |
| Short sales (Intraday mood, off at the start) | Yes, same day only | Never |

A cheap or newly listed share counts as one, whichever section it was found in. This is asked again just before an order is sent. [Tests](docs/experiments.md) found no sign that analysing more companies gives better results.

Whether these trades earn money is not known. They follow the same rules as the backtests below, with their weaknesses.

## Prices

Choose the source in Settings and switch whenever you like.

| Source | Cost | Notes |
|---|---|---|
| Public | Free | About 15 minutes late. Works without an account. |
| Upstox | Free | Live: each price arrives by itself, usually in under half a second. Needs an Upstox account and an **Analytics Token** (read-only, lasts one year) from [Upstox developer apps](https://account.upstox.com/developer/apps), Analytics tab. |
| Kite Connect | ₹500 a month | Live. If it stops, Upstox takes over and the top bar says so. |

During market hours Upstox streams the shares and indices on your screen, up to 600 at once. If the stream breaks, Skymoney reconnects by itself and asks every few seconds meanwhile. The top bar turns to **Prices delayed** when NIFTY's latest price is over 12 seconds old, and to **Not updating** after a minute. The lists of a section show the last close until you press Analyse.

## Finding stocks

- Every section lists all its members before any analysis. Set how many to analyse, up to the whole section, and press **Analyse**. The first scan of a stock takes about 0.4 seconds, so 200 take about a minute and all small caps about 16 minutes. You can stop at any time.
- Large cap is the 100 biggest companies on NSE by market value, mid cap the next 150, and small cap everyone else.
- **Fetch market** downloads the lists again and shows what joined or left each section. Lists also refresh by themselves every day. A new IPO appears on the evening of its first trading day.
- **Search** (Ctrl+K) covers NSE stocks, ETFs, bonds, mutual funds and indices. SME shares, BSE-only shares, futures, options and commodities are not covered.

## Changing plans

Settings has two switches: where prices come from, and which Zerodha app places real orders. Keys for a Personal and a Connect app are both kept, so you can move between plans without pasting them again. The top bar names the price source in use and the time of its latest price. A Personal app has no prices, live or delayed.

## Real stop losses

A real stop loss is an order that waits at Zerodha. When the price reaches the stop, Zerodha places a sale with a lowest price 3% below it. In shares that may move only 5% a day it is 1%, because Zerodha refuses prices outside the day's limits. A share that opens far below its stop can still jump past the order. Skymoney then shows a red warning until the shares are sold or protected again. It looks once when it starts and once a minute during market hours, and it needs to be running and signed in for that. It never sells by itself.

Stops set with an older version keep 1% of room until you change them.

## Connecting Zerodha for POWER mode

1. Create a **Personal** app (free) at [Kite developers](https://developers.kite.trade/apps).
2. Set its redirect URL to `http://127.0.0.1:5010/kite`. Leave the postback URL empty.
3. Register your static IP address there. Zerodha rejects API orders from any other address. Funds and holdings can be read without it.
4. Paste the API key and secret into Settings, then sign in. Zerodha ends the session every day, so you sign in once each trading day.

Mutual funds and bonds are ranked for research. Mutual fund orders are placed in Coin, not here.

## How it decides

1. **Company accounts** (profitability, growth, debt, cash, valuation) give Strong, Average or Weak.
2. **Style.** Strong and average companies suit holding for months, because costs eat most of what shorter trades make. The usual hold is 6 months, and Settings can change it for each section. ETFs keep swings of a few weeks, because tests gave no clear reason to change them. Penny stocks and new arrivals were not tested, so each share gets its own period there. Weak ones that trade heavily and move a lot suit short trades of days to a few weeks. Weak and thinly traded ones are avoided.
3. **Twenty price strategies** vote. Each one's weight comes from how well it has ranked the stocks in that section so far, using only results known at the time. They learn from the companies that were in the section back then, not only from today's list. The first scan of a section each month takes a little longer for that reason.
4. **News.** Headlines of the past week, from Upstox, four business papers and NSE filings, may move the vote by at most five points. The limit is there because old news cannot be tested.
5. **Plan.** Target and stop come from support, resistance and simulated price paths. Every path assumes that the market grows by 10% a year, which is too high in a bad decade. The engine suggests one of four styles and an exact period inside it (1 day to 1 year). You can open all ten periods; five years is never suggested, because it cannot be checked. The number of simulated futures is in Settings, 500 to 10,000, and Backtest has its own. More makes the "hits target first" chance steadier, not higher. Position size follows the risk per trade in Settings.
6. **AI review** explains the case, reads the headlines, can suggest a holding period, and can pick between stop and target levels already calculated. It never changes the signal, invents a price or places an order.

| Signal | Meaning |
|---|---|
| **Buy** (green) | Enough votes, a sound company and a plan that pays after costs. #1 to #10 mark the strongest in the list. The backtest buys only those. |
| **Sell** (red) | A steady fall with more sell votes than buy votes. It can be sold short, for the same day only, because that is all NSE's cash market allows. [In tests](docs/experiments.md) such short sales lost a little after costs, so treat it as a warning first. |
| **Watch** (blue) | Not good enough yet. |
| **Avoid** (yellow) | It keeps changing direction and ends where it began, or it is a weak company that hardly trades. This describes the past two months. In tests such shares were no harder to predict afterwards than others. |

A "90% buy" vote means the strategies agree. It does **not** mean a 90% chance of profit.

**The speedometer** on a share's page and on the Live bot page shows these votes as a needle, from Strong Sell to Strong Buy, with three small ones for trend, dip-buying and money flow. It is for the eye only: no verdict, plan or order reads it. In [a check over four years](docs/experiments.md) the zones told little about what came next.

**Locked shares.** At the lower daily limit hardly anybody buys, so a stop loss does not help. Skymoney gives no Buy for 5 trading days after such a day, nor while a share is locked at its upper limit. TEST orders and the backtests do not fill when nobody is on the other side. If a share you hold gets locked, the bell tells you. The share's page also shows when NSE has it under special watch (ASM, GSM or ESM), and in Intraday mood there is no Buy for a share that may not be bought and sold on the same day.

**Costs of your own trade size.** Selling delivery shares has a fixed fee, so small trades cost more: about 2.6% of a ₹700 trade, 0.7% of ₹5,000 and 0.45% of ₹50,000, with slippage. The order form and each suggested trade show the costs in rupees and percent, and the expected result at that size.

The "hits target first" chances were checked on 88,499 plans from 2018 to 2026. For every holding time from 4 days to a year they were right within 1.5 points on average. [Test 8 in the diary](docs/experiments.md) has the details.

## Screens worth knowing

- **Mood**, the first choice in Settings. **Longterm** is the default: the strategies read daily candles, for holds of months. In **Intraday** they read 15-minute candles and vote on the next trading day only. The whole engine follows it: Analyse, Top performers, the Automation, the Live bot, the Scorecard and the Backtest. [What changes in each](#the-two-moods) is below. Company accounts, fair value and news stay the same. On a share's page, pick any other holding time and press **Analyse for ...**: the strategies then run again on the candles that suit it (30-minute for 5 days, hourly for 2 weeks and 1 month, half-day for 3 months, daily for 6 months and longer). In Intraday mood, longer times ask first. These shorter votes describe the moment. In [a check](docs/experiments.md) they did not predict what came next.
- **Top performers** lists the biggest risers and fallers of today and of the trading day before. **Analyse these** runs the engine on just those shares. The refresh time is set on that page, from 1 second to 1 hour, 5 minutes by default. It shows what has moved already, not what will.
- **Charts** open for every instrument, from one day to ten years. Your entry, target, stop loss and waiting orders are drawn on them, and the last candle moves with live prices.
- **The details of a share** open on the right. Drag the pane's left edge to change its width; the app remembers it. Drag it all the way left, or press ⇤, and it covers the list. Drag it back, press ⇥ or close it with ✕ to see the list again. A double-click on the edge gives the usual width.
- **Order book**, on the page of a share or ETF, shows the gap between buyers and sellers, how that compares with its usual size, the five best prices on each side and what your quantity would cost now. It needs live prices. It is **information only**; the automation uses it to wait for a better moment. [How it works](docs/market-microstructure.md).
- **Fair value**, on the page of an analysed company, compares the price with a rough worth: the cash owners could take out in future, and what the market pays for similar companies. It says Undervalued, Fairly valued, Overvalued or Cannot say, and how fast profit must grow to deserve the price. It is **information only**: no verdict, vote, plan or order uses it, and in [a rough check over 2026](docs/experiments.md) it did not predict returns. The AI may explain it, and an explanation with a figure that was not given to it is dropped.
- **Portfolio** shows the day's profit beside the total. On weekends, on holidays and before 9:15 am it is that of the last trading day. With real money it is before charges. It also shows the holding period behind each position, the one the engine advised, and the days gone and left. **Reanalyze** checks today whether waiting still pays, and can set a new period with its own stop and target. It says Sell when buy votes are below 35%, as the backtest does. A holding planned for 3 months or less is judged on the candles of its own holding time. The results stay until 9 am of the next trading day, behind **Show results**. On weekends and holidays the page and the bell remind you to reanalyze, because news still comes out: it then searches the headlines about each holding again.
- **Scorecard** writes down what the engine promised for the strongest Buys of every large, mid and small cap analysis, and follows each one on real prices to its end, bought or not. A promise is judged only when its whole planned time is over, because stop losses are hit sooner than targets. After 30 of those it compares the promised average with the real one, leaves out what the market itself did, and counts promises made around the same days as partly one event. Each mood has its own scorecard. It says **Pause** when the gap is too wide for bad luck, or when an account falls 30% below its best, which happened on about 1 day in 100 in the tests. It gives advice only: it never blocks or places an order. ETFs, penny stocks, new arrivals, more small caps and short sales from the automation are followed apart and do not change the verdict.

## The two moods

| | Longterm | Intraday |
|---|---|---|
| Strategies read | Daily candles | 15-minute candles, with volume and moves compared to what is usual at that time of day |
| A trade lasts | Up to 6 months, or as set | One day, sold by 3:15 pm at the latest |
| Automation | Buys for months | Buys in the morning until 2:00 pm, sells at the stop, the target or 3:10 pm |
| Live bot | Votes every minute, a Buy lasts months | Votes when a 15-minute candle closes, no new Buy after 2:30 pm, every Buy ends by 3:15 pm. Needs Upstox |
| Scorecard | Follows each promise for months | Follows each promise on that day's 15-minute candles |
| Backtest | 4 years, or any years since 2008 | About 45 trading days, because free 15-minute candles do not go back further. It grows as you use the app |

- **Switching** takes back suggested trades of the other mood that were not sent yet, also approved ones. Shares you hold and orders on their way are left alone. Holdings are always reviewed on daily candles, so a share bought for months is not sold because of one bad afternoon.
- **Real money in Intraday mood** gets a suggestion only when the trade is expected to pay after costs. In the backtest of 28 December 2026 not one trade was. With TEST money the trades are suggested anyway, and each says what it is expected to lose.
- **Real same-day trades** get a stop loss at Zerodha at once. Skymoney has to stay open to sell at the target or at 3:10 pm. If it cannot sell, it tells you to do it in Kite.
- **Short sales** can be switched on in Settings, for Intraday mood and TEST money only. They lost money after costs in every test. A share locked at its upper limit cannot be bought back, and the loss can then be larger than what you put in.
- **Sell by**, in the order form, says when a buy ends: 3:15 pm the same day, or later. In Intraday mood it starts on 3:15 pm.
- **Same-day targets are far.** About 13 in 100 are reached, and most trades end at 3:15 pm. In [a test](docs/experiments.md) nearer targets were reached more often but did not earn more.
- **Trailing stop loss (TEST only).** Once a trade has gained as much as it risked, the stop loss follows the best price and never moves back. Bought at 100 with a stop of 98, the stop moves to 101 when the price reaches 102. It is on for same-day trades and off for longer ones. Change it in Settings, or tick **Use a trailing stop loss** in the order form of one trade. For a share you already hold, switch it on or off under **Manage** in the portfolio; it is saved at once. In [a test](docs/experiments.md) more trades ended in profit, but they did not earn more.
- **Stop loss at the closing price (TEST only).** Small caps often dip below their stop loss during the day and close above it again. With this rule a dip does not sell. If the share **closes** below the stop, it is sold at the first price of the next trading day. A big fall to the emergency line, twice as far away as the stop, still sells at once. New small cap trades kept longer than a day start with it, penny stocks do not. Switch it in Settings, in the order form or under Manage. In [a test](docs/experiments.md) over 19 years it earned about 0.5% more a trade. Each stopped trade lost a little more, and the account still fell up to 46%.
- **Size labels.** Each share in the portfolio shows what it is: Large cap, Mid cap, Small cap, ETF, Bond or Mutual fund, and also Penny stock or New arrival.
- **Target hit early (TEST only).** If a trade reaches its target in the first half of its planned time, it is not sold. The stop loss moves to the target, follows the best price from there, and the portfolio marks the trade in blue: **Target hit, holding for more**. A longer trade needs a holding period for this. In [a test](docs/experiments.md) it gained a little and hardly ever lost. Most same-day trades were still sold within five minutes. Settings has the switch.
- **Convert to longterm (TEST only).** A share bought for the same day can be kept: Portfolio, **Manage**, **Convert to longterm**, before 3:15 pm. You pay the difference to delivery charges, and Skymoney then shows which holding period fits. Short sales cannot be converted. For real money, use Convert in Zerodha's Kite app.
- **Momentum** is a rule about the past year and does not follow the mood.

## What the backtests showed

**The swing plan of 1 to 6 weeks**, the default until 25 December 2026. Four years to 23 December 2026, after charges, slippage and dividends. Holding for months has replaced it; see the second table:

| Section | Engine per year | Same group, held equally | Plain 12-month momentum | NIFTY 50 fund | Engine's worst fall | Chance it is skill |
|---|---|---|---|---|---|---|
| Large cap (100) | 6.0% | 14.2% | 7.1% | 10.1% | -19.5% | 26% |
| Mid cap (150) | 7.5% | 16.4% | 30.5% | 10.1% | -24.4% | 12% |
| Small cap (250) | 17.6% | 14.9% | 26.8% | 10.1% | -44.8% | 33% |

**There is no good evidence yet that the engine beats simply holding.** It trailed in large and mid caps. In small caps it came out slightly ahead, with a much deeper fall. None of the "chance it is skill" figures is near the 95% that would count as good evidence, and they were worked out with an easier rule than the app uses now. Small changes move the results by a few points a year, so read them as rough. Use TEST mode for a good while before risking real money.

**Holding for 6 months.** This is the plan the app now suggests for strong and average companies. The engine as it is now, on 2018 to 2026, as the average of six settings:

| Section | Return a year | After income tax, about | Worst fall | Same group, held equally | Its worst fall |
|---|---|---|---|---|---|
| Large cap | 7.9% | 6% | -26% | 11% | -42% |
| Mid cap | 12.7% | 10% | -22% | 12% | -48% |
| Small cap | 17.7% | 14% | -27% | 10% | -63% |

A NIFTY 50 fund made 11.7% a year over the same years, and about 10.7% after tax when sold once at the end. So in large caps a simple index fund did better. In small caps the engine did better, but these years were used to improve it, so expect less. The falls are much smaller than when holding. These figures are from before the repairs of 28 December 2026, which moved the last four years by -4 to +4 points a year ([test 13](docs/experiments.md)). Read the returns as rough: moving the time limit by a few days changed them by up to 3 points. A different period for each section (9 months for mid caps, 3 for small caps) looked better at first, but the gain was mostly luck or extra risk. [Test 5 in the diary](docs/experiments.md) has the details, and Settings can still change the period.

The Backtest page also shows the result after income tax, and what idle cash could add in a liquid fund. Tax takes 2 to 4 points a year. "Chance it is skill" allows for about 200 versions of the rules tried while building the engine.

### Choosing the years

On the Backtest page, set Period to **Choose years** and pick any start and end year from 2008. Both years are included. Long periods run in stretches of about five years so they fit in memory, take several minutes, and download older prices the first time. A backtest runs only when you press **Run test**; Analyse never starts one.

### The live bot, signals only

The Live bot page watches up to 40 shares and ETFs that you choose. While the market is open, it follows live prices and runs all 20 strategies once a minute, with the price so far as today's price. In Intraday mood they run when a 15-minute candle closes.

- **It only shows signals.** It never buys or sells anything, neither with real money nor in TEST. Acting on a signal is up to you.
- **A signal changes only when a 15-minute candle closes.** Between two closes, the page shows which way the votes are leaning. Click a share to see how each strategy votes.
- **In Intraday mood it also says Short sale and Buy back.** These are followed like a Buy, turned around, and counted apart.
- **Every Buy is followed to its end.** It comes with a stop and a target, and the share then stays on Buy or Hold. It turns to Sell at once when the price reaches either of them, or at a candle close when buy votes are below 35% or the planned time is over. The page then says how that Buy ended. There is no new Buy in that share on the same day.
- **Shares in your own portfolio** say Hold or Sell.
- **Every change is written down** with its time, price and reason.
- **The AI you chose in Settings comments** on a new Buy or Sell, at most 10 times a day. It cannot change anything. A cloud AI costs a little for each answer. Settings can switch this off.
- It needs live prices (Upstox or Kite Connect) and a running app, open or beside the clock. If a stop or target was reached while the app was closed, the bot says so when it next starts.

The signals have not been shown to earn anything. In a replay of 2025 and 2026 on 60 mid caps, the average Buy ended 0.2% lower, before costs, and 29 in 100 ended higher. [Test 7 in the diary](docs/experiments.md) has the details.

### Momentum, in TEST only

The Momentum page runs one simple rule with its own virtual money: once a month, hold the 20 small or mid caps that rose most over the past year, leaving out the latest month. On 2008 to 2022, years it had not been judged on before, it made 18.6% a year in small caps and 11.1% in mid caps, against 5.4% and 7.1% for holding the same groups. It also fell 79% and 74% along the way, and only the small-cap lead is clear evidence. It failed in large caps, so they are not offered.

- Press **Start with TEST money** once, then **Make this month's changes** when the page says they are due (every 21 trading days).
- It keeps its own cash and record, apart from the TEST account. It has no stop losses, because the tested rule had none.
- It cannot place real orders.

Details and failed ideas are in [the experiment diary](docs/experiments.md).

### How the test is kept honest

- **Companies of the time.** Each half-year uses AMFI's official size list from that date, so companies that later shrank, merged or failed are included. Those lists start in 2018; from 2008 to 2017 companies are ranked by the value traded in them each day. Prices of those no longer on NSE ship with the app.
- **The live plan.** Stops, targets, time limits and the "costs eat the gain" rule come from the same code as the live screen, using only what was known the evening before. The 20 strategies tested alone use a fixed stop and target.
- **Fair comparisons.** Held and momentum portfolios pay the same costs. NIFTY is a real index fund that keeps its dividends.

What it still cannot do: company accounts are not tested, because their past publishing dates are not available, so every stock uses the holding time you pick. Partial sales suggested on the live screen are not replayed. Tax leaves out surcharge. Penny stocks and ETFs still use today's members. For penny stocks that makes the past look worse than it was, because many are penny stocks now only because they fell. Demergers are treated as neutral on the day.

In early January and July, refresh the company lists (needs `openpyxl`, downloads about 600 MB the first time):

```powershell
python tools/build_history.py
```

## Security

- Keys are kept in the system's password store (Windows Credential Manager or the Linux keyring), never in files or logs. On a Linux system without a keyring, they are forgotten when Skymoney closes.
- The desktop app has no local web server (the server edition does, see [docs/SERVER.md](docs/SERVER.md)). During Zerodha sign-in only, a listener on this computer accepts one reply and closes.
- Skymoney's own requests go only to a fixed list of market, news, broker and AI addresses, over HTTPS. An AI address is used only after you save a key for it. Yahoo prices and accounts come through the `yfinance` library, and Ollama is reached on this computer only.
- Order confirmations work once and expire after 60 seconds.
- Suggested trades are sealed when they are made. A trade whose saved details were changed afterwards is refused.
- Only one part of the program can send real orders, and the automation goes through it as well.
- The Linux file installs only packages that match stored checksums.

## Development

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
python -m PyInstaller packaging/skymoney.spec --noconfirm
python tools/build_linux.py
python -m pip_audit --disable-pip --require-hashes -r packaging/requirements.lock
```

After changing `requirements.txt`, refresh the lock:

```powershell
python -m uv pip compile requirements.txt --generate-hashes --universal --python-version 3.11.5 --no-header -o packaging/requirements.lock
```

`Skymoney.exe --self-test` opens the window, checks it, and writes `selftest.json` to the data folder (`~/.skymoney`, or `SKYMONEY_HOME` if set).
