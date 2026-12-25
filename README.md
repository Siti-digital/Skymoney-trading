# Skymoney

A personal desktop trading engine for Indian markets. It reads company accounts first, then prices, and gives a buy, hold and sell vote for each stock with an entry, target, stop loss and expected holding time. A local AI model (Ollama) reviews each case. Nothing runs in the cloud.

Personal use only. It is a decision aid, not investment advice, and it can lose money.

## Start

| System | How |
|---|---|
| Windows | Run `dist\Skymoney.exe` |
| Linux (x86-64) | `chmod +x Skymoney-linux.sh && ./Skymoney-linux.sh` as your normal user. The first run downloads about 300 MB once. If system libraries are missing, it prints the one `apt` command to run. Add `--add-to-menu` for a menu entry. |
| From source | `D:/ai-env/Scripts/python.exe -m skymoney` |

For AI reviews, keep Ollama running with the model chosen in Settings (default `qwen3.5:4b`). Everything else works without it.

## The two modes

The switch is at the top right. Skymoney always starts in TEST.

- **TEST** trades with pretend money, ₹10,00,000 by default. Change the amount in Settings. Orders fill only during market hours, with Zerodha's charges and slippage taken off.
- **POWER** uses your real Zerodha account. Every order needs your confirmation. Settings hold limits on order size, orders per day and daily loss, and there is a halt button.

## Prices

Choose the source in Settings and switch whenever you like.

| Source | Cost | Notes |
|---|---|---|
| Public | Free | About 15 minutes late. Works without an account. |
| Upstox | Free | Live. Needs an Upstox account and an **Analytics Token** (read-only, lasts one year) from [Upstox developer apps](https://account.upstox.com/developer/apps), Analytics tab. |
| Kite Connect | ₹500 a month | Live. If it stops, Upstox takes over and the top bar says so. |

## Finding stocks

- Every section lists all its members before any analysis. Set how many to analyse, up to the whole section, and press **Analyse**. The first scan of a stock takes about 0.4 seconds, so 200 take about a minute and all small caps about 16 minutes. You can stop at any time.
- Large cap is the 100 biggest companies on NSE by market value, mid cap the next 150, and small cap everyone else.
- **Fetch market** downloads the lists again and shows what joined or left each section. Lists also refresh by themselves every day. A new IPO appears on the evening of its first trading day.
- **Search** (Ctrl+K) covers NSE stocks, ETFs, bonds, mutual funds and indices. SME shares, BSE-only shares, futures, options and commodities are not covered.

## Changing plans

Settings has two switches: where prices come from, and which Zerodha app places real orders. Keys for a Personal and a Connect app are both kept, so you can move between plans without pasting them again. The top bar names the price source in use and the time of its latest price. A Personal app has no prices, live or delayed.

## Connecting Zerodha for POWER mode

1. Create a **Personal** app (free) at [Kite developers](https://developers.kite.trade/apps).
2. Set its redirect URL to `http://127.0.0.1:5010/kite`. Leave the postback URL empty.
3. Register your static IP address there. Zerodha rejects API orders from any other address. Funds and holdings can be read without it.
4. Paste the API key and secret into Settings, then sign in. Zerodha ends the session every day, so you sign in once each trading day.

Mutual funds and bonds are ranked for research. Mutual fund orders are placed in Coin, not here.

## How it decides

1. **Company accounts** (profitability, growth, debt, cash, valuation) give Strong, Average or Weak.
2. **Style.** Strong and average companies suit holding for months, because costs eat most of what shorter trades make. Weak ones that trade heavily and move a lot suit short trades of days to a few weeks. Weak and thinly traded ones are avoided.
3. **Twenty price strategies** vote. Each one's weight comes from how well it has ranked the stocks in that section so far, using only results known at the time.
4. **Plan.** Target and stop come from support, resistance and simulated price paths. The number of simulated futures is in Settings, 500 to 10,000. More makes the "hits target first" chance steadier, not higher. Backtests always use 1,200. Position size follows the risk per trade in Settings.
5. **AI review** explains the case, can move the vote by at most five points, and can pick between stop and target levels already calculated. It cannot invent a price or place an order.

A "90% buy" vote means the strategies agree. It does **not** mean a 90% chance of profit.

## What the backtests showed

Four years to 23 December 2026, after charges, slippage and dividends, with the default settings and the swing plan of 1 to 6 weeks, which was the default until 25 December 2026. Average companies now get the 2 to 6 month plan; [test 3 in the diary](docs/experiments.md) compares the two:

| Section | Engine per year | Same group, held equally | Plain 12-month momentum | NIFTY 50 fund | Engine's worst fall | Chance it is skill |
|---|---|---|---|---|---|---|
| Large cap (100) | 6.0% | 14.2% | 7.1% | 10.1% | -19.5% | 26% |
| Mid cap (150) | 7.5% | 16.4% | 30.5% | 10.1% | -24.4% | 12% |
| Small cap (250) | 17.6% | 14.9% | 26.8% | 10.1% | -44.8% | 33% |

**There is no good evidence yet that the engine beats simply holding.** It trailed in large and mid caps. In small caps it came out slightly ahead, with a much deeper fall. None of the "chance it is skill" figures is near the 95% that would count as good evidence. Small changes move the results by a few points a year, so read them as rough. Use TEST mode for a good while before risking real money.

### Choosing the years

On the Backtest page, set Period to **Choose years** and pick any start and end year from 2008. Both years are included. Long periods run in stretches of about five years so they fit in memory, take several minutes, and download older prices the first time. A backtest runs only when you press **Run test**; Analyse never starts one.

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

What it still cannot do: company accounts are not tested, because their past publishing dates are not available, so every stock uses the holding time you pick. Partial sales suggested on the live screen are not replayed. Penny stocks and ETFs still use today's members. For penny stocks that makes the past look worse than it was, because many are penny stocks now only because they fell. Demergers are treated as neutral on the day.

In early January and July, refresh the company lists (needs `openpyxl`, downloads about 600 MB the first time):

```powershell
D:/ai-env/Scripts/python.exe tools/build_history.py
```

## Security

- Keys are kept in the system's password store (Windows Credential Manager or the Linux keyring), never in files or logs. On a Linux system without a keyring, they are forgotten when Skymoney closes.
- No local web server. During Zerodha sign-in only, a listener on this computer accepts one reply and closes.
- Skymoney's own requests go only to a fixed list of market and broker addresses, over HTTPS. Yahoo prices and accounts come through the `yfinance` library, and Ollama is reached on this computer only.
- Order confirmations work once and expire after 60 seconds.
- The Linux file installs only packages that match stored checksums.

## Development

```powershell
D:/ai-env/Scripts/python.exe -m pip install -r requirements.txt -r requirements-dev.txt
D:/ai-env/Scripts/python.exe -m pytest -q
D:/ai-env/Scripts/python.exe -m PyInstaller packaging/skymoney.spec --noconfirm
D:/ai-env/Scripts/python.exe tools/build_linux.py
D:/ai-env/Scripts/python.exe -m pip_audit --disable-pip --require-hashes -r packaging/requirements.lock
```

After changing `requirements.txt`, refresh the lock:

```powershell
D:/ai-env/Scripts/python.exe -m uv pip compile requirements.txt --generate-hashes --universal --python-version 3.11.5 --no-header -o packaging/requirements.lock
```

`Skymoney.exe --self-test` opens the window, checks it, and writes `selftest.json` to the data folder (`~/.skymoney`, or `SKYMONEY_HOME` if set).
