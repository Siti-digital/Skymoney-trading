# The order book in Skymoney

What the app shows and uses from the order book, how each number is worked out, and what it does not claim.

## What it is for

| Used for | Not used for |
|---|---|
| Showing you the cost of trading a share right now | Any Buy, Sell, Watch or Avoid signal |
| Telling you when the gap is wider than usual for that share | Votes, targets, stop losses or holding times |
| Making an approved automatic trade wait for a fairer moment | Suggesting, enlarging or changing a trade |

The reason is in the research. What the book says about the next price fades within seconds to minutes. Skymoney holds shares for months, so the book can improve an entry but cannot pick a share.

- Changes in the best prices and sizes explain much of the price move *in the same* 10 seconds ([Cont, Kukanov, Stoikov](https://arxiv.org/abs/1011.6402)). Their power to forecast is much smaller and is gone after a few minutes ([Cont, Cucuringu, Zhang](https://arxiv.org/html/2112.13213v4)).
- The sizes at the best prices help to guess the direction of the next single price step ([Gould, Bonart](https://arxiv.org/abs/1512.03492)). They say nothing about weeks.
- Large orders move the price by roughly the square root of their size ([review](https://arxiv.org/html/2411.13965v3)). For one person's order the gap is usually the bigger cost.
- On NSE, gaps are widest just after the opening and narrower from late morning to early afternoon ([NSE paper](https://nsearchives.nseindia.com/content/research/comppaper128.pdf)). That is why automatic trades wait until 9:30 am.

## Where the numbers come from

Upstox or Kite Connect sends the five best buying and selling prices with their sizes. Free delayed prices have no order book, so the panel says that live prices are needed.

| Shown | Formula |
|---|---|
| Gap | best selling price − best buying price, also as a % of the middle price |
| Lean | (shares wanted − shares offered) ÷ (shares wanted + shares offered), over five levels |
| Balance price | (selling price × buying size + buying price × selling size) ÷ (both sizes) |
| Cost for your quantity | your shares taken from the levels one after the other, best price first |
| Usual gap | the middle value of one reading a minute over the past two weeks, for shares you looked at |

The usual gap shows after 30 minutes of readings. Minute readings are kept for two weeks and then become one line a day. At most 40 shares are recorded at once.

## When it refuses

The panel says "cannot be used" and gives the reason, and no number is guessed, when

- one side is empty, for example at an upper or lower limit;
- a level has no price or size, or the levels are out of order;
- the best buying price is not below the best selling price;
- the picture is more than 15 seconds old, or took more than 30 seconds to arrive.

## How the automation uses it

It is asked only about a trade you have approved. The trade waits, and is looked at again a few seconds later, when

- the gap is wider than your limit in Settings (0.50% unless you change it), or twice its usual size;
- the price jumped by more than 0.60% between two looks;
- fewer shares than twice your order are offered inside the approved price range;
- the order book cannot be used.

If it never improves before the last entry time, the trade is dropped for the day and the reason is written down. In TEST with free delayed prices this check is skipped, because there is no order book. Real money always needs it.

## What it does not claim

- Orders in the book can be cancelled at any time. A large order on show is not a promise.
- It cannot see who is behind an order, hidden sizes, or the reason for a change. It never says that institutions or fast traders are active, or that someone is manipulating the price.
- It compares displayed sizes between two pictures. That is not order flow: cancelled and traded orders look the same.
- Nothing here has been shown to raise returns. It can only lower the cost of getting in.

## Left out on purpose

Models that learn from the book, trade direction guesses, and selling or buying on a lean. They need every single change in the book, which neither broker sends, and holding times of seconds. Costs in India would eat them.
