"""User settings: plain numbers and choices, each with a hard valid range."""

from __future__ import annotations

import json
import os
import threading

from .paths import data_dir

# name: (default, low, high) for numbers, (default, choices) for options, (default,) for switches
SPEC: dict[str, tuple] = {
    "feed": ("public", ("public", "upstox", "kite")),
    "kite_plan": ("personal", ("personal", "connect")),  # which Zerodha app places orders
    "test_capital": (1_000_000.0, 5_000.0, 1_000_000_000.0),
    "risk_per_trade_pct": (1.0, 0.1, 5.0),
    "max_position_pct": (15.0, 1.0, 100.0),
    "max_open_positions": (10, 1, 50),
    "penny_price": (20.0, 1.0, 100.0),
    "new_listing_days": (365, 30, 1095),
    "slippage_bps": (10.0, 0.0, 200.0),
    "futures": (5_000, 500, 10_000),  # simulated price paths behind each live plan
    "min_buy_pct": (65, 50, 95),
    # A stop loss that follows the best price (diary, test 21). Distances are counted in the distance to the first stop
    "trail_day": (True,),  # new same-day trades start with it
    "trail_long": (False,),  # and longer ones
    "trail_start": (1.0, 0.0, 5.0),  # the profit at which it begins to follow
    "trail_gap": (0.5, 0.1, 5.0),  # how far behind the best price it stays
    # A target reached in the first half of the planned time (diary, test 22): the stop goes to the target and the trade is held on
    "ride": (True,),
    "ride_room": (0.0, 0.0, 1.0),  # how far before the target that stop begins, in the same distances
    # A stop loss that counts only at the closing price (diary, test 23), for small caps held longer
    "closing_small": (True,),  # new small cap trades start with it
    "closing_line": (2.0, 1.25, 5.0),  # the emergency line that still sells at once, in the same distances
    "mood": ("long", ("long", "intraday")),  # which candles the strategies read: daily, or 15 minutes for the next day
    # The usual hold for strong and average companies, by section (diary, test 5). "best" picks for each share
    "hold_large": ("6M", ("best", "3M", "6M", "9M", "1Y")),
    "hold_mid": ("6M", ("best", "3M", "6M", "9M", "1Y")),
    "hold_small": ("6M", ("best", "3M", "6M", "9M", "1Y")),
    "ai_enabled": (True,),
    "ai_provider": ("ollama", ("ollama", "claude", "gpt", "gemini", "grok", "deepseek", "openrouter")),
    "ai_model": ("qwen3.5:4b", None),  # the one Ollama runs
    "ai_model_claude": ("claude-opus-5-6", None),
    "ai_model_gpt": ("", None),  # chosen from the maker's own list once a key is saved
    "ai_model_gemini": ("", None),
    "ai_model_grok": ("", None),
    "ai_model_deepseek": ("deepseek-flash", None),
    "ai_model_openrouter": ("openrouter/auto", None),
    "ai_auto_top": (5, 0, 20),
    "power_max_order": (25_000.0, 100.0, 10_000_000.0),
    "power_max_daily_orders": (10, 1, 200),
    "power_max_daily_loss": (5_000.0, 100.0, 10_000_000.0),
    "movers_every": (300, 1, 3600),  # seconds between refreshes of Top Performers
    "movers_show": (10, 10, 20),
    "side_width": (0, 0, 4000),  # the details pane, in pixels. 0: the usual width
    "bot_on": (False,),  # the live bot, which only shows signals
    "bot_ai": (True,),  # ask the AI about a new BUY or SELL
    "kite_callback_port": (5010, 1024, 65535),
    # The automation: research at night, approved trades the next morning
    "auto_on": (False,),
    "auto_mode": ("test", ("test", "power", "both")),
    "auto_time": ("21:00", ("18:30", "19:00", "19:30", "20:00", "20:30", "21:00", "21:30", "22:00", "22:30", "23:00", "23:30")),
    "auto_enter": ("09:30", ("09:20", "09:25", "09:30", "09:45", "10:00", "10:30", "11:00")),
    "auto_until": ("15:00", ("11:30", "12:00", "13:00", "14:00", "15:00")),
    "auto_large": (True,),
    "auto_mid": (True,),
    "auto_small": (True,),
    "auto_etf": (False,),
    "auto_penny": (False,),
    "auto_new": (False,),
    "auto_bond": (False,),  # bonds and funds only in the Longterm mood
    "auto_mf": (False,),
    # How many of each section to analyse. 0 means MAX: everything there is, also when the section grows
    "auto_n_large": (100, 0, 5000),
    "auto_n_mid": (150, 0, 5000),
    "auto_n_small": (250, 0, 5000),
    "auto_n_etf": (50, 0, 5000),
    "auto_n_penny": (50, 0, 5000),
    "auto_n_new": (50, 0, 5000),
    "auto_n_bond": (50, 0, 5000),
    "auto_n_mf": (50, 0, 5000),
    "auto_top": (10, 1, 50),  # strongest Buys of a section that may be suggested
    "auto_etf_real": (False,),  # ETFs begin with TEST money only
    "auto_short": (False,),  # also short sales, in the Intraday mood, with TEST money only
    "auto_min_health": (50, 0, 100),  # business score a company needs
    "auto_min_turnover": (2.0, 0.1, 1000.0),  # crore rupees traded a day
    "auto_max_new": (3, 1, 20),  # new trades suggested a day, in each account
    "auto_max_sector": (3, 1, 20),  # companies of one sector held at once
    "auto_max_exposure": (100.0, 10.0, 100.0),  # % of the account that may be in shares
    "auto_max_spread": (50.0, 5.0, 300.0),  # widest gap between buyers and sellers, in hundredths of a percent
    "auto_ai": (True,),
}

_lock = threading.RLock()
_cache: dict | None = None


def _file():
    return data_dir() / "settings.json"


def clean(name: str, value):
    if name not in SPEC:
        raise ValueError(f"Unknown setting: {name}")
    spec = SPEC[name]
    default = spec[0]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be on or off")
        return value
    if isinstance(default, str):
        value = str(value).strip()
        choices = spec[1]
        if choices is not None and value not in choices:
            raise ValueError(f"{name} must be one of {', '.join(choices)}")
        if choices is None and not (0 < len(value) <= 80 and all(ch.isalnum() or ch in "._:/-" for ch in value)):
            raise ValueError(f"{name} contains characters that are not allowed")
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not (spec[1] <= number <= spec[2]):  # also rejects NaN
        raise ValueError(f"{name} must be between {spec[1]:g} and {spec[2]:g}")
    return int(number) if isinstance(default, int) else number


def load() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            values = {k: v[0] for k, v in SPEC.items()}
            try:
                saved = json.loads(_file().read_text("utf-8"))
            except (OSError, ValueError):
                saved = {}
            for key, value in (saved.items() if isinstance(saved, dict) else ()):
                try:
                    values[key] = clean(key, value)
                except ValueError:
                    pass
            _cache = values
        return dict(_cache)


def get(name: str):
    return load()[name]


def update(changes: dict) -> dict:
    global _cache
    with _lock:
        values = load()
        for key, value in changes.items():
            values[key] = clean(key, value)
        temp = _file().with_suffix(".tmp")
        temp.write_text(json.dumps(values, indent=2), "utf-8")
        os.replace(temp, _file())
        _cache = values
        return dict(values)
