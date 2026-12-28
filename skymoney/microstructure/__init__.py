"""The order book: who is waiting to buy and sell a share right now, and what that means
for the cost of getting in or out.

It is information and a check on the moment of an entry. It never makes a BUY or SELL
signal, never changes a vote or a plan, and has no way to reach an order function.
`features` holds the arithmetic, `recorder` remembers what is usual for a share.
"""
