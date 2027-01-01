"""Which Skymoney this is. The `webserver` branch runs on a computer that is always
on and is opened in a browser. It trades TEST money only, for good: with TEST_ONLY
on, POWER cannot be switched on, Zerodha and the AI companies cannot be reached,
and the only key that can be saved is the read-only Upstox token."""

TEST_ONLY = True
KEYS = frozenset({"upstox_token"})
CLOSED_HOSTS = frozenset({"api.kite.trade", "api.anthropic.com", "api.openai.com", "generativelanguage.googleapis.com", "api.grok.com", "api.deepseek.com", "openrouter.ai"})
WHY = "This Skymoney trades TEST money only"
