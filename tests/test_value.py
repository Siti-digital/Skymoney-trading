"""Fair value: sensible sums, honest refusals, and no way to move a signal."""
import inspect
import json
import re
from datetime import date

import pytest

from skymoney import bot, brain, config, db, scanner, scorecard
from skymoney.analysis import ensemble, fundamentals, plan, value

TODAY = date(2026, 12, 28)


def company(profit=(120, 110, 100, 90), sales=(1200, 1100, 1000, 900), equity=(600, 550, 500, 450), pe=15.0, industry="Widgets", mcap=1800.0, **kw):
    crore = 1e9
    return {"info": {"industry": industry, "sector": "Things", "marketCap": mcap * crore, "trailingPE": pe, "priceToBook": mcap / equity[0]}, "currency": "INR",
            "years": ["2026-03-31", "2025-03-31", "2024-03-31", "2023-03-31"], **{k: [None if x is None else x * crore for x in v] for k, v in (("profit", profit), ("sales", sales), ("equity", equity))}} | kw


def look(facts, price=100.0, mcap=1800e9):
    return value.assess("ME", facts, price, mcap, 100.0, TODAY)


@pytest.fixture
def peers():
    """Eight ordinary companies at about 15 times profit."""
    def fill(pe=15.0, count=8):
        for n in range(count):
            db.cache_put(f"fund:P{n}", company(pe=pe + n - 4, mcap=(pe + n - 4) * 120))
        value.forget()
    fill()
    yield fill
    value.forget()


def test_a_company_that_never_grows_is_worth_its_yearly_cash(monkeypatch):
    monkeypatch.setattr(value, "ECONOMY", 0.0)
    monkeypatch.setattr(value, "LATER", 0.0)
    assert value.worth(100.0, 0.0, 0.2, 0.125) == pytest.approx(100 / 0.125)  # the textbook sum


def test_worth_moves_the_right_way():
    base = value.worth(100, 0.10, 0.2, 0.115)
    assert value.worth(100, 0.15, 0.2, 0.115) > base > value.worth(100, 0.05, 0.2, 0.115)
    assert value.worth(100, 0.10, 0.3, 0.115) > base > value.worth(100, 0.10, 0.2, 0.135)
    assert value.worth(200, 0.10, 0.2, 0.115) == pytest.approx(2 * base)


def test_turning_the_price_around_gives_back_the_growth():
    price = value.worth(100, 0.14, 0.25, 0.125)
    assert value.needed(price, 100, 0.25, 0.125) == pytest.approx(0.14, abs=1e-4)
    assert value.needed(1e9, 100, 0.25, 0.125) is None


def test_the_same_company_is_cheap_fair_and_dear_at_different_prices(peers):
    seen = [look(company(), price)["verdict"] for price in (20, 100, 400)]
    assert seen == ["Undervalued", "Fairly valued", "Overvalued"]
    v = look(company(), 100)
    assert v["low"] < 100 < v["high"] and v["cash"]["low"] < v["cash"]["mid"] < v["cash"]["high"] and v["peers"]["count"] == 8


def test_the_range_does_not_depend_on_the_price(peers):
    a, b = look(company(), 90), look(company(), 110)
    assert a["cash"] == b["cash"] and a["peers"]["mid"] == pytest.approx(b["peers"]["mid"], rel=0.01)


def test_methods_that_disagree_give_no_answer(peers):
    peers(pe=80.0)  # everything alike is very expensive
    v = look(company(), 160)
    assert v["verdict"] == "Cannot say" and "disagree" in v["why"] and v["low"] is None and v["cash"]


@pytest.mark.parametrize("facts, word", [
    (None, "No accounts"),
    (company(profit=(120, -5, 100, 90)), "loss"),
    (company(profit=(120, 110)), "three full years"),
    (company(profit=(120, 110, None, 90)), "three full years"),
    (company(profit=(50, 110, 100, 90)), "swings"),
    (company(equity=(600, 550, -1, 450)), "Net worth|net worth"),
    (company(industry="Insurance - Life"), "policies"),
    (company(years=["2024-03-31", "2023-03-31", "2022-03-31"]), "old"),
    (company(pe=None), "twelve months"),
    (company(pe=3.0), "Something big"),
    (company(currency="EUR"), "exchange rate"),
])
def test_accounts_that_cannot_carry_a_value_get_no_number(peers, facts, word):
    v = look(facts)
    assert v["verdict"] == "Cannot say" and re.search(word, v["why"]) and v["low"] is None


def test_too_few_similar_companies_and_an_unknown_size(peers):
    assert "similar companies" in look(company(industry="Rockets", info=company(industry="Rockets")["info"] | {"sector": "Space"}))["why"]
    assert look(company(), mcap=0.0)["verdict"] == "Cannot say"


def test_dollar_accounts_are_turned_into_rupees(peers, monkeypatch):
    monkeypatch.setattr(value, "_rate", lambda: 90.0)
    rupee = company()
    dollar = rupee | {"currency": "USD", "ttm": 120e9 / 90} | {k: [x / 90 for x in rupee[k]] for k in ("profit", "sales", "equity")}
    assert look(dollar)["cash"] == look(rupee | {"ttm": 120e9})["cash"]
    monkeypatch.setattr(value, "_rate", lambda: None)
    assert look(dollar)["verdict"] == "Cannot say"


def test_saved_accounts_in_an_unknown_currency_are_read_again():
    old = company()
    del old["currency"]
    assert not fundamentals._odd(old)
    old["profit"] = [x / 90 for x in old["profit"]]
    assert fundamentals._odd(old) and not fundamentals._odd(old | {"currency": "USD"})


def test_odd_accounts_never_break_the_page(monkeypatch):
    s = scanner.Scan()
    s.items = {"ME": {"symbol": "ME", "close": 100.0, "mcap": 1e12}}
    monkeypatch.setattr(value, "assess", lambda *a: 1 / 0)
    assert scanner.fair_value({"symbol": "ME", "kind": "equity", "price": 100}, s) is None
    assert scanner.fair_value({"symbol": "ME", "kind": "etf", "price": 100}, s) is None


def test_nothing_that_decides_ever_looks_at_the_fair_value():
    """Information only. If a signal, plan, bot or scorecard starts to use it, this fails on purpose."""
    for part in (ensemble, plan, bot, scorecard, scanner._row, scanner.reanalyze):
        assert not re.search(r"fair_value|value\.assess", inspect.getsource(part))
    text = inspect.getsource(scanner)
    assert text.count("fair_value(") == 3  # its definition, the page, and what the AI is told


# ---------- the AI may explain, not calculate ----------

FAIR = {"verdict": "Overvalued", "price": 2125.0, "low": 1130.0, "high": 2140.0, "needed_growth": 18.6}


@pytest.mark.parametrize("text, kept", [
    ("The price of ₹2,125 needs 18.6% growth a year for 10 years.", True),
    ("The price of 2125 needs about 19% growth.", True),
    ("It looks dear because growth was slow.", True),
    ("I think it is really worth ₹1,750.", False),
    ("It should trade at 35 times earnings.", False),
])
def test_an_explanation_with_a_made_up_figure_is_dropped(text, kept):
    assert (brain._own_figures(text, FAIR) == text) is kept
    assert brain._own_figures(text, None) == ""


def test_an_answer_without_the_new_part_still_works(monkeypatch):
    config.update({"ai_enabled": True})
    answer = {"summary": "s", "for": [], "against": [], "news_tone": "good", "tilt": 0, "stop_option": 0, "target_option": 0, "period_option": 0}
    monkeypatch.setattr(brain, "_ask_ollama", lambda text: (json.dumps(answer), "m"))
    assert brain.explain({"fair_value": FAIR}, [], [])["value"] == ""
    monkeypatch.setattr(brain, "_ask_ollama", lambda text: (json.dumps(answer | {"value": "Dear: it needs 18.6% growth."}), "m"))
    assert brain.explain({"fair_value": FAIR}, [], [])["value"].startswith("Dear")
