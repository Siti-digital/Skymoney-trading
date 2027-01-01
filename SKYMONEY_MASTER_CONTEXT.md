# Skymoney: master context

Everything a person or an AI assistant needs to know before working on this project. **Keep it current:** every change to the software also updates this file (the section it touches, and the change log at the end).

Last updated: 1 January 2027. Version 1.1.0.

**This repository is public.** Never write keys, passwords, email addresses, account numbers or paths of a private computer here or anywhere else in it.

## 1. What it is

Skymoney is a personal desktop trading engine for Indian markets (NSE cash market). It reads company accounts first, then prices, and gives each share a signal with an entry, target, stop loss and holding time. It can trade pretend money by itself and real money through Zerodha after approval.

- **Made by:** Kunal Kashyap, Founder & CEO, Campus2Job. The names stand at the bottom left of the app.
- **For:** personal use by its owner. It is a decision aid, not investment advice.
- **Form:** one Windows program (`dist/Skymoney.exe`) and one Linux file (`dist/Skymoney-linux.sh`). No server.
- **Honest state:** there is no good evidence yet that the engine beats simply holding an index fund. See section 9.

| Word in the app | Meaning |
|---|---|
| TEST | Pretend money, real prices, real costs. On at every start |
| POWER | The real Zerodha account |
| Mood | Longterm (daily candles, holds of months) or Intraday (15-minute candles, same-day trades). The whole engine follows it |
| Votes | Share of the 20 strategies that say buy or sell. 90% is agreement, not a 90% chance of profit |
| Plan | Entry, stop, target and holding time of one share |
| Trade, suggested trade | A plan sized for one account by the automation, waiting for an answer |

## 2. Rules that must never be broken

1. A real order needs the owner's approval, given at the order or for that exact trade beforehand. POWER is off at every start, and so is **Allow real orders**.
2. Only `broker/guard.py` may reach Zerodha's order calls. The automation goes through it as well.
3. An unclear answer from the broker is looked up and never sent a second time.
4. The Live bot only shows signals. The Scorecard and Momentum never place real orders.
5. Short sales, penny stocks, new arrivals, bonds and funds never use real money in the automation.
6. The AI writes comments. It cannot change a signal, a number, an approval or an order. News moves the votes by at most 5 points.
7. The speedometer, fair value and order book are information only. The automation uses the order book to wait for a better moment, never to choose a share.
8. Keys live in the system's password store, never in files or logs. All own requests are HTTPS to a fixed list of hosts (`net.py`).
9. The screen has a strict content policy: no `innerHTML`, `eval` or inline style attributes. Tests check this.
10. Results are reported honestly: costs included, failures kept in the diary, no promise of profit.
11. Tests never touch the network or the real account (`tests/conftest.py`).

Ideas the owner has turned down, not to be proposed again: a limit on total risk across positions, using each share's real gap as its cost, and the "live-candle opening fix".

## 3. How it is built

Python 3.12, a `pywebview` window and plain JavaScript (no framework). Data is one SQLite file in `~/.skymoney` (or `SKYMONEY_HOME`). The page is handed to the window as text, so the desktop app has no web server. The `webserver` branch adds one, see section 3a.

```
Screen (ui/*.js)  ->  api.py  ->  scanner / automation / broker / data
                                      |
                          one background job at a time (scanner.job)
                          watcher loop: fills, stops, real protection (api._watch)
                          automation loop: every 4 seconds (automation/runner.py)
```

`ask("method", ...)` on the screen calls the method of the same name in `api.py`. Each call checks its input and returns `{ok, data}` or `{ok, error}`. The screen asks `state` every 2.5 seconds and streamed prices several times a second.

### Files

| File | What it does |
|---|---|
| `skymoney/api.py` | Everything the screen may ask for, and the watcher loop |
| `skymoney/app.py`, `desktop.py`, `selftest.py` | The window, the icon beside the clock, start with Windows, `--self-test` |
| `skymoney/scanner.py` | Runs an analysis from start to end, Reanalyze, details of a share |
| `skymoney/reviews.py` | Keeps what Reanalyze said, and knows when news should be read again |
| `skymoney/today.py` | The day's profit of the TEST and the Zerodha account |
| `skymoney/config.py` | Every setting with its default and limits |
| `skymoney/db.py`, `vault.py`, `paths.py`, `net.py`, `clock.py`, `money.py` | Database, key store, folders, the only door to the internet, Indian time, rupee format |
| `skymoney/brain.py` | The AI: local through Ollama, or Claude, GPT, Gemini, Grok, DeepSeek, OpenRouter with an own key |
| `skymoney/bot.py` | Live bot, signals only |
| `skymoney/movers.py` | Top performers |
| `skymoney/momentum.py` | Monthly momentum with its own pretend money |
| `skymoney/scorecard.py` | What the engine promised against what happened |
| `skymoney/holding.py` | Planned holding time, warnings about locked shares |
| `skymoney/backtest.py`, `daytest.py` | Backtests of the two moods |
| `analysis/` | `strategies` (the 20), `ensemble` (votes and verdict), `plan` (stop, target, size, simulated futures), `ranges` (candles for each holding time), `fundamentals`, `value`, `trend`, `locks`, `income` (bonds and funds) |
| `automation/` | `runner` (when), `research` (night), `proposals` (sizing and limits), `store` (trades, log, bell), `execution` (morning), `market_days` (holidays), `accounts` |
| `broker/` | `guard` (gate to real money), `kite` (Zerodha), `login`, `paper` (TEST account), `costs` |
| `data/` | `universe` (sections), `feeds` and `stream` (live prices), `prices`, `bars`, `chart`, `indices`, `news`, `funds`, `past` (companies of the time), `watch` (daily limits, special watch) |
| `microstructure/` | Order book arithmetic and what is usual for a share |
| `ui/` | `index.html`, `app.css`, and `charts.js` + `automation.js` + `app.js`, joined into one script |
| `tools/` | `devserver.py` (browser preview, TEST only), `build_linux.py`, `build_history.py` |
| `docs/experiments.md` | The experiment diary: every test, also the failed ones |
| `docs/market-microstructure.md` | How the order book part works |
| `README.md` | The guide for users |

### Database tables

`account`, `positions`, `orders`, `equity` (TEST account), `mom_*` (Momentum), `bot_*` (Live bot), `promises` (Scorecard), `live_plans`, `live_log`, `protect` (real orders and their stop losses), `book_*` (order book), `auto_runs`, `auto_plans`, `auto_log`, `bell` (automation; the log cannot be changed or deleted), `cache`, `hist` (downloaded data). Small kept answers sit in `cache`, for example `review:test`, `review:power` and `day_pnl`.

## 3a. The server edition (branch `webserver` only)

For an Ubuntu computer that is always on, opened from anywhere through Tailscale. It has its own TEST account and never shares anything with the desktop app. Guide for the owner: `docs/SERVER.md`.

| File | What it does |
|---|---|
| `skymoney/edition.py` | `TEST_ONLY = True` on this branch. `guard` refuses POWER, `kite` and `net` refuse Zerodha and the AI companies, `vault` keeps only `upstox_token`, `api` refuses the settings that lead there. Each place checks by itself |
| `skymoney/keyfile.py` | Keys in `keys.sealed`, AES-256-GCM. The master key comes from systemd (`LoadCredentialEncrypted`, `/etc/skymoney/key.cred`) |
| `skymoney/gate.py` | One account: setup code, scrypt hash, sessions (7 days idle, 30 days at most), waiting after 5 wrong tries. File `gate.json` |
| `skymoney/server.py` | `python -m skymoney.server`, on 127.0.0.1:8770 only. Checks the host name, the origin, the session and a word that only its own pages know. `CLOSED` lists the methods it never offers |
| `ui/door.html`, `ui/door.js` | The sign-in page |
| `packaging/server_header.sh`, `tools/build_server.py` | The one-file installer `dist/Skymoney-server.sh`: install, connect, status, new-code, uninstall |
| `tests/test_server.py` | The lock, the encryption, the sign-in and the web checks |

- The screen hides what does not apply through `S.boot.test_only` and `S.boot.web`, and has a phone layout below 760 px.
- The server uses half of Upstox's request allowance, because the allowance is per user and the laptop may run too. Ollama may take 420 seconds, for larger models.
- `tests/conftest.py` switches `TEST_ONLY` off for the older tests, so that the whole engine stays tested. Never merge `TEST_ONLY = True` into `main`.
- Tested on Ubuntu 24.04 (WSL): install, update, crash, new code, uninstall, encryption, a full analysis. Not tested: a real Tailscale network, a TPM chip, a live Upstox token on the server.

## 4. Prices and data

| Source | Use | Cost |
|---|---|---|
| Yahoo through `yfinance` | Daily history, company accounts, 15-minutes-late prices | Free |
| Upstox Analytics Token | Live prices by stream, news, holidays. The owner's choice today | Free |
| Zerodha Kite Connect | Live prices, may be used later | ₹500 a month |
| Zerodha Personal app | Real orders, funds, holdings. No prices | Free |
| NSE, AMFI, mfapi.in | Official lists, closing prices, funds, size lists | Free |
| Four business papers, NSE filings, Upstox | Headlines of the past week | Free |

NSE's closing file is usually out by about 7 pm. If Kite prices fail, Upstox takes over and the top bar says so.

## 5. How a decision is made

1. **Accounts** give Strong, Average or Weak.
2. **Style and holding time** follow from that. The usual hold is 6 months for large, mid and small caps.
3. **Twenty strategies vote**: trend (10), dip-buying (5), money flow (3), low volatility and candle patterns. Each is weighted by its past record in that section.
4. **News** adds or takes at most 5 points.
5. **Plan**: stop and target from support, resistance and 5,000 simulated futures. Costs for the real size are shown.
6. **Verdict**: Buy, Watch, Avoid or Sell. A Buy needs at least 65% buy votes, a sound company and a plan that pays after costs.
7. **AI** explains, if switched on.

A holding is judged Sell when its buy votes fall below 35%, the same rule as in the backtest.

## 6. Sections of the app

- **Top performers, Large cap, Mid cap, Small cap, Penny stocks, ETFs, Bonds, Mutual funds, New arrivals, Index**: lists, Analyse, and details on the right. The details pane can be dragged to any width or cover the list; its width is remembered.
- **Portfolio**: account value, the day's profit, total profit, holdings, orders, Reanalyze.
- **Automation**, **Live bot**, **Momentum**, **Backtest**, **Scorecard**, **Settings**.

### Portfolio in detail

- **The day's profit** belongs to a trading day: today from 9:15 am, and until then, on weekends and on holidays that of the last trading day. Shares held overnight count from the previous close, shares bought that day from the buying price, shares sold up to the selling price. TEST includes charges. Zerodha's is before charges, and its result is kept once the day is over, because Zerodha clears the day's trades overnight. Mutual funds add nothing to it, because their price has no day before it in our data.
- **Reanalyze** answers are kept until 9 am of the next trading day, for each account and share. The page shows a line with **Show results**, and a link in each row. A new answer replaces the older one for the same share.
- **Size labels:** under each name, from `universe.badges` (large, mid, small by market value, ETF, bond, fund, plus penny and new arrival). They are left out while the lists cannot be read, and the page asks once more after 6 seconds.
- **Manage** switches the trailing stop and the closing-price stop of one TEST position at once (`api.test_switch`), without Save.
- **Days without trading:** the page and the bell (once, from 10 am) remind you to reanalyze, which searches the news about each holding again. The bell does this with the automation off too. The result shows headlines, warns about mostly bad news and gives the market's own mood. News is judged by a count of good and bad words.

## 7. The automation

| When | What |
|---|---|
| 9:00 pm, or by hand at any time | Research of the chosen sections (500 shares by default, about 2 minutes) for the next trading day. If NSE's prices are not out it waits and tries every 20 minutes |
| Any time after | At most 3 new trades a day in each account, plus sales. The owner approves or rejects each one |
| 9:30 am to 3:00 pm | Each approved trade is checked again (price inside the range, cash, limits, order book) and sent once |
| 3:35 pm | Report |

- An approval is sealed to one version of a trade on one day. If anything changes, it must be approved again.
- **Approving opens the share beside the page**, with the approved quantity, range, stop loss, target and holding time, already filled into the order form. The full analysis loads by itself. Searching for the share later shows the same box.
- **Ordering it yourself:** the approved trade is then marked **Placed by you** and the automation leaves it alone, so nothing is ordered twice. If your order is refused, the approval counts again. If a real order gets no clear answer, it does not.
- States of a trade: waiting, approved, sending, sent, unsure, done, closed, hand, skipped, rejected, expired, withdrawn, failed.
- Real money also needs POWER on, that day's Zerodha sign-in, live prices and **Allow real orders**.

### Same-day trades

- In the Intraday mood every share opens on the plan that is out by 3:15 pm, and the order form has **Sell by**: 3:15 pm (product MIS) or Later (delivery, CNC). Only MIS trades are closed by themselves. Short sales are always MIS.
- TEST closes them at the stop, the target or the first price from 3:15 pm. A share that does not trade after 3:15 pm is closed at its last price at 3:31 pm. If the app was closed, this is done at the next start.

### Trailing stop loss (TEST and Backtest)

- The rule is one function, `analysis/trailing.py: follow`. Distances are counted in R, the distance from the entry to the first stop. From `trail_start` (1 R of profit) the stop stays `trail_gap` (0.5 R) behind the best price and never moves back. The target and 3:15 pm still count.
- `trail_day` (on) and `trail_long` (off) set the start value of the order form, the backtest page and the automation's TEST trades. Each trade can be switched with a checkbox in the order form or under Manage in the portfolio.
- `broker/paper.py` keeps `trail`, `first_stop` and `best` with each position. A stop moved by hand follows only later prices. Days on which the app was closed are replayed from daily candles: a day's best price counts from the next day on.
- **Closing-price stop (`closing_small`, on).** For delivery shares and ETFs, bought and not sold short. A price below the stop during the day does nothing. `paper._judge` compares each closing price once with the stop (from 3:50 pm, or the next morning if the app was off; `judged` keeps the last one). A close below queues a sale for the first price of the next trading day, shown under Waiting orders, where it can be cancelled. The emergency line (`trailing.line`, `closing_line` = 2 R below the entry) sells at once. `paper._missed` replays days on which the app was closed. Without room for an emergency line above zero the stop counts at once.
- New longer trades in small caps start with it (`universe.swings`, not penny stocks), also those of the automation in TEST and shares converted to longterm. It works together with trailing and with the early target: their stops are then judged at the close too. Backtests: `Rules.close_line`. Real orders do not have it, because a stop order at Zerodha sells at the first touch.
- **Early target (`ride`, on).** A target reached in the first half of the planned time (`holding.early`: entry to 3:15 pm, or trading days of the holding period) does not sell. `paper._ride` puts the stop at the target, or `ride_room` R before it (0), switches the trailing on and notes the time in `hit`. From then on the stop follows at any profit, the target is no exit, and the portfolio shows a blue "Target hit, holding for more". Without a holding period a delivery share is sold at its target. Backtests: `Rules.ride_gap`.
- **Convert to longterm.** `paper.convert` turns a same-day TEST buy into a delivery holding before 3:15 pm, charges the difference, drops the plan, and the screen starts Reanalyze to choose a holding period. Not for short sales, and not for real orders.
- Real orders do not trail, are sold at their target and cannot be converted here. Zerodha's own trailing stop covers delivery but not same-day trades, and its public API documents have no field for it (January 2027).

## 8. Real money

`guard.prepare` checks an order and returns a ticket that lives 60 seconds; `guard.confirm` spends it once. Limits (defaults): ₹25,000 an order, 10 orders a day, ₹5,000 loss a day. Each real buy gets a stop loss and a target waiting at Zerodha (GTT); the sale at the stop has a lowest price 3% below it, or 1% for shares with a 5% daily limit. Skymoney looks once a minute whether real holdings are still protected and gives a red warning if not. Zerodha needs a registered static IP address for API orders, and a new sign-in every day.

## 9. What the tests showed

Full tables are in `docs/experiments.md` and `README.md`.

- **6-month hold, 2018 to 2026, a year:** large 7.9%, mid 12.7%, small 17.7%, against 11.7% for a NIFTY 50 fund. Worst falls 22% to 27%. These years were also used to improve the engine, so expect less.
- **Short holds lose to costs.** The old 1 to 6 week plan trailed holding in large and mid caps.
- **Intraday and short sales** lost money after costs.
- **Plain momentum** did best in small and mid caps, but fell more than 70% along the way.
- **Same-day targets** are reached in 13% of trades, because they lie about a whole day's swing away. Nearer ones (26%) were tried and taken back by the owner: they earn no more after costs (tests 19 and 20).
- **A trailing stop** wins more often and earns no more (test 21). Same-day Buys above zero: 40% to 42%, shorts 42% to 44%. Longer holds: the same trades earn slightly less.
- **Holding on after an early target** gains a little and hardly ever loses (test 22): +0.1% on same-day trades that got there, about +1% on longer ones. 82% to 87% of same-day ones are sold within 5 minutes.
- **A stop judged at the closing price** suits small caps held for months (test 23, built for TEST and Backtest): +0.5% a trade over today's stop in both 2008-2017 and 2018-2026, with an emergency line at 2 R. About 2 in 3 stopped small caps close above their stop again the same day. Trailing stops made small caps worse, and it does nothing for same-day trades.
- **"Hits target first" chances** were right within 1.5 points on average.
- **The speedometer zones, fair value and analysing more companies** showed no gain.

## 10. Working on it

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q -n 6
python tools/devserver.py 8765
python -m PyInstaller packaging/skymoney.spec --noconfirm
python tools/build_linux.py
python tools/build_server.py   # branch webserver
```

- **Preview:** the dev server uses `.devdata` in the project and cannot use POWER. The real data folder is never used for development.
- **Self-test of a build:** `Skymoney.exe --self-test` with `SKYMONEY_HOME` set to an empty folder writes `selftest.json`. It should say `ok: true`, 17 navigation buttons and at least 40 analysed rows.
- **After a new Windows build:** put its SHA-256 into the README. A running Skymoney locks the file, so it must be closed first.
- **Linux:** the file is rebuilt only when the owner asks. It carries every file of the app; packed data must stay byte for byte the same.
- **Style:** dense code, long lines, plain-English comments that say why. Simple English on the screen, no long dashes, every number with its unit.
- **Each change:** tests for the rule it adds, a look in the browser, the full test run, then this file and the README.
- **Git:** work lands on `main`. `R&D reports/PROMPT.txt` (kept out of git) lists only what is not built yet.

## 11. Known limits

- Company accounts are not part of the backtests, because their publishing dates are not known.
- Analysis on the page after an approval compares the share with its 30 nearest neighbours, so its votes can differ a little from the night's research. The approved numbers do not change.
- The formula for the day's profit in POWER follows Zerodha's field names; its documentation does not spell out the sum. It has been tested with made-up answers, not against a real account yet.
- The desktop app runs on the owner's computer. If that is off, nothing is researched, sent or watched; stop losses at Zerodha still hold.
- The Windows file is not signed, so Windows warns about it.

## 12. Not built yet

- **The whole app, real money included, on a rented server** (Oracle Cloud). The TEST-only server edition exists on the `webserver` branch.

## 13. Change log

| Date | Change |
|---|---|
| 1 Jan 2027 | Branch `webserver`: a TEST-only edition for an always-on Ubuntu computer, with sign-in, encrypted Upstox token, one-file installer, Tailscale step and phone layout |
| 1 Jan 2027 | Closing-price stop with an emergency line for longer small cap TEST trades and Backtest (test 23). Checkboxes for both kinds of stop in the order form, switches under Manage, and size labels in the portfolio. Windows and Linux builds |
| 1 Jan 2027 | Trailing stop loss for TEST trades, the automation's TEST trades and both backtests (test 21). Holding on after an early target (test 22). Convert to longterm. Windows and Linux builds |
| 31 Dec 2026 | Intraday buys placed by hand are same-day trades (they were delivery, so they stayed open overnight), **Sell by** in the order form, and same-day trades in shares without a late price are closed too. Nearer same-day targets were tried and taken back (tests 19 and 20) |
| 31 Dec 2026 | Approving a trade opens the share with its numbers in the order form, and ordering it yourself stops the automation from ordering it too. Reanalyze results are kept until 9 am of the next trading day, with a news reminder on days without trading. The day's profit in Portfolio. This file. Windows build only |
| 29 Dec 2026 | Details pane of any width, developer's name. Before that: sections and numbers for the automation, locked-share protection, costs of the own trade size, speedometer |
| 28 Dec 2026 | Holding times with candles of their own, Longterm and Intraday moods, automation, fair value, order book |
| 23 to 27 Dec 2026 | First version for Windows and Linux, then honest backtests, 6-month holds, Live bot, Momentum, Scorecard |
