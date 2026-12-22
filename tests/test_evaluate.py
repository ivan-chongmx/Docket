"""The evaluation's answer conversion, scoring and run loop. Only the AI service is replaced."""

import datetime
import json

import pytest

from docket import ai, evaluate
from docket.evaluate import answer_date, money, score

JPEG = b"\xff\xd8\xff\xe0 page "


@pytest.mark.parametrize(
    "text, cents",
    [("$26.09", 2609), ("$ 889,20", 88920), ("1 019,94", 101994), ("1,234.50", 123450), ("12", 1200), ("", None)],
)
def test_money(text, cents):
    assert money(text) == cents


@pytest.mark.parametrize(
    "text, date, readable",
    [
        ("5/19/2017", datetime.date(2017, 5, 19), True),
        ("26/09/2011 26/09/2011", datetime.date(2011, 9, 26), True),
        ("09/13/15,", datetime.date(2015, 9, 13), True),
        ("04NOV'17", datetime.date(2017, 11, 4), True),
        ("Jul19'14", datetime.date(2014, 7, 19), True),
        ("19-Sep-2015", datetime.date(2015, 9, 19), True),
        ("JEU18DECEMBBE2014 2014-12-18", datetime.date(2014, 12, 18), True),
        ("FRI23-10-92", datetime.date(1992, 10, 23), True),
        ("03/04/2015", None, True),  # day and month could be swapped, so it isn't scored
        ("2013/05/21", datetime.date(2013, 5, 21), True),
        ("", None, True),
        ("Ncv22'14", None, False),
        ("tuesday", None, False),
        ("31/02/2015", None, False),
    ],
)
def test_answer_date(text, date, readable):
    assert answer_date(text) == (date, readable)


def receipt(**change):
    j = dict(store_name="MASTORISDINER", date="04NOV'17", subtotal="8.98", total="9.60", line_items=[
        dict(item_name="HAM&EGGBURRITO", item_value="4.98"), dict(item_name="SSPANCAKES", item_value="4.00")])  # fmt: skip
    return json.dumps({"json": repr(j | change)})


def test_a_receipt_answer():
    kind, a = evaluate.answer(receipt())
    assert kind == "receipt" and a["supplier"] == "MASTORISDINER" and a["date"] == "2017-11-04"
    assert a["total"] == 960 and a["items"][1] == {"description": "SSPANCAKES", "amounts": [400]}
    assert a["doubts"] == []


def test_doubtful_receipts_are_flagged_and_incomplete_ones_left_out():
    _, a = evaluate.answer(receipt(subtotal="9.00", line_items=[
        dict(item_name="TEA", item_value="0.00"), dict(item_name="", item_value="9.00")]))  # fmt: skip
    assert a["items"] == [{"description": "TEA", "amounts": [0]}]
    assert a["doubts"] == ["a line costs $0.00", "the lines add up to $0.00"]
    assert evaluate.answer(receipt(total="")) is None
    assert evaluate.answer(receipt(line_items=[])) is None
    assert evaluate.answer(receipt(date="FRI23-10-92")) is None  # Docket can't store a date before 2000
    assert evaluate.answer("not json") is None


def test_an_invoice_answer_drops_the_address_and_takes_either_amount():
    j = {
        "header": {"invoice_date": "09/18/2015", "seller": "Bradley-Andrade 9879 Elizabeth Common Lake Jonathan"},
        "items": [{"item_desc": "Chess table", "item_net_worth": "889,20", "item_gross_worth": "978,12"}],
        "summary": {"total_net_worth": "$ 889,20", "total_gross_worth": "$ 978,12"},
    }
    kind, a = evaluate.answer(json.dumps({"json": repr(j)}))
    assert kind == "invoice" and a["supplier"] == "Bradley-Andrade" and a["date"] == "2015-09-18"
    assert a["items"] == [{"description": "Chess table", "amounts": [88920, 97812]}] and a["doubts"] == []


ANSWER = dict(supplier="MASTORISDINER", date="2017-11-04", total=960, items=[
    {"description": "HAM&EGGBURRITO", "amounts": [498]}, {"description": "SSPANCAKES", "amounts": [400, 440]}])  # fmt: skip


def reading(**change):
    r = dict(supplier="Mastoris Diner", date="2017-11-04", total="9.60", line_items=[
        {"description": "Ham & egg burrito", "amount": "4.98"}, {"description": "SS Pancakes", "amount": "4.40"}])  # fmt: skip
    return r | change


def test_a_perfect_reading():
    assert score(ANSWER, reading()) == dict(supplier=True, date=True, total=True, items_found=2, items=2)


def test_each_field_can_miss():
    lines = [{"description": "Ham & egg burrito", "amount": "4.89"}, {"description": "Waffles", "amount": "4.00"}]
    wrong = reading(supplier="Mastoris Cafe", date="2017-04-11", total="9.66", line_items=lines)
    assert score(ANSWER, wrong) == dict(supplier=False, date=False, total=False, items_found=0, items=2)


def test_a_supplier_matches_when_one_name_holds_the_other():
    assert score(dict(ANSWER, supplier="Walmart Walmart"), reading(supplier="Walmart"))["supplier"]
    assert score(dict(ANSWER, supplier="MASALAZONE"), reading(supplier="Masala Zone Soho"))["supplier"]
    assert not score(ANSWER, reading(supplier="  "))["supplier"]


def test_a_line_matches_when_one_name_holds_the_other():
    lines = [{"description": "Ham & egg burrito with salsa", "amount": "4.98"}, {"description": "Pancakes", "amount": "4.40"}]
    assert score(ANSWER, reading(line_items=lines))["items_found"] == 2


def test_an_exact_name_wins_over_a_shorter_one():
    a = dict(ANSWER, items=[{"description": "PASTA", "amounts": [500]}, {"description": "SALAD", "amounts": [500]}])
    lines = [{"description": "Pasta Salad", "amount": "5.00"}, {"description": "Pasta", "amount": "5.00"}]
    assert score(a, reading(line_items=lines))["items_found"] == 2


def test_a_line_is_found_only_once():
    twice = dict(ANSWER, items=[ANSWER["items"][0]] * 2)
    assert score(twice, reading())["items_found"] == 1


def test_an_unscored_date_and_a_failed_reading():
    assert score(dict(ANSWER, date=None), reading())["date"] is None
    assert score(ANSWER, {"error": "unreadable"}) == dict(supplier=False, date=False, total=False, items_found=0, items=2)
    assert score(ANSWER, reading(supplier=None, total=None))["supplier"] is False


def test_report():
    full = dict(supplier=True, date=True, total=True, items_found=2, items=2)
    half = dict(supplier=False, date=None, total=True, items_found=1, items=4)
    rows = evaluate.report([("receipt", full), ("receipt", half), ("invoice", full)]).splitlines()
    assert rows[1].split() == ["receipts", "2", "50%", "100%", "of", "1", "100%", "50%"]
    assert rows[3].split() == ["all", "3", "67%", "100%", "of", "2", "100%", "62%"]


def test_rates_skip_unscored_dates():
    full = dict(supplier=True, date=True, total=True, items_found=2, items=2)
    half = dict(supplier=False, date=None, total=False, items_found=1, items=6)
    assert evaluate.rates([full, half]) == dict(supplier=50, date=100, total=50, lines=37.5)


# ---------- the run loop ----------


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Three practice photos and one test photo. `replies` queues the AI service's replies."""
    monkeypatch.setenv("DOCKET_DATA", str(tmp_path))
    monkeypatch.setenv("DOCKET_AI_KEY", "test")
    monkeypatch.setenv("DOCKET_AI_MODEL", "some/model")
    (tmp_path / "eval" / "photos").mkdir(parents=True)
    chosen = []
    for n, which in enumerate(["practice", "practice", "practice", "test"]):
        (tmp_path / "eval" / "photos" / f"k{n}.jpeg").write_bytes(JPEG)
        chosen.append(dict(key=f"k{n}", kind="receipt", set=which, photo=f"k{n}.jpeg", answer=ANSWER))
    (tmp_path / "eval" / "sample.json").write_text(json.dumps(chosen))
    replies = []

    def complete(messages):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)

    monkeypatch.setattr(ai, "complete", complete)
    monkeypatch.setattr(evaluate.time, "sleep", lambda s: None)
    return replies


def saved():
    return sorted(p.stem for p in evaluate.readings_dir().glob("*.json"))


LIMIT = ai.AIError("The AI service's limit is used up. Try again later.")
GOOD = reading(gst=None, number=None)


def test_run_waits_once_at_a_limit_then_resumes_where_it_stopped(setup):
    setup += [GOOD, LIMIT, GOOD, LIMIT, LIMIT]
    with pytest.raises(SystemExit, match="Stopped after 2"):
        evaluate.run("practice")
    assert saved() == ["k0", "k1"] and evaluate.readings_dir().name.startswith("some_model-")

    setup += [GOOD]
    evaluate.run("practice")
    assert saved() == ["k0", "k1", "k2"] and setup == []
    evaluate.run("practice")  # nothing left, so nothing is sent


def test_an_unreadable_photo_scores_zero_and_dropped_photos_are_skipped(setup, capsys):
    (evaluate.home() / "review.csv").write_text("\ufeffkey,kind,set,doubts,decision\nk1,receipt,practice,x,Drop\n", encoding="utf-8")
    setup += ["no json here", GOOD]
    evaluate.run("practice")
    assert json.loads((evaluate.readings_dir() / "k0.json").read_text()) == {"error": ai.UNREADABLE}
    assert saved() == ["k0", "k2"]
    evaluate.show_score("practice")
    out = capsys.readouterr().out
    assert "receipts         2       50%" in out and "k0 (receipt): supplier, date, total, lines 0/2" in out


def test_nolines_keeps_the_photo_but_not_its_lines(setup):
    (evaluate.home() / "review.csv").write_text("key,kind,set,doubts,decision\nk1,receipt,practice,x, NoLines \n", encoding="utf-8")
    by_key = {e["key"]: e for e in evaluate.entries("practice")}
    assert by_key["k1"]["answer"]["items"] == [] and by_key["k0"]["answer"]["items"]


def test_run_refuses_demo_mode(setup, monkeypatch):
    monkeypatch.delenv("DOCKET_AI_KEY")
    with pytest.raises(SystemExit, match="Demo mode"):
        evaluate.run("practice")
