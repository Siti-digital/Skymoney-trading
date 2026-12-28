"""The automation: research at night, your answer, and approved trades the next morning.

    runner      when each stage is due, and one place that says what is going on
    research    analyses the sections and your holdings after the market has closed
    proposals   turns the best of that into trades that fit your account and limits
    store       keeps trades, runs, the log and the bell in the database
    execution   checks each approved trade again in the morning, then sends it
    market_days which days NSE trades

Python does all the arithmetic. The AI writes comments for you to read, and nothing it
says can change a number, approve a trade or reach an order. Real orders go through
broker/guard.py and nowhere else.
"""
