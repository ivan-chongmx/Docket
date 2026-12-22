"""Tests send real requests to the app with a temporary database. Only the AI service is replaced."""

import csv
import datetime
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from docket import ai, app, demo

JPEG = b"\xff\xd8\xff\xe0 page "
PNG = b"\x89PNG\r\n\x1a\n page"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCKET_DATA", str(tmp_path))
    for name in ("DOCKET_AI_KEY", "DOCKET_AI_URL", "DOCKET_AI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    return TestClient(app.app)


@pytest.fixture
def model(web, monkeypatch):
    """Queue the AI service's replies. `model.asked` keeps what was sent to it."""

    class Model(list):
        pass

    replies = Model()
    replies.asked = []

    def complete(messages):
        replies.asked.append(messages)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)

    monkeypatch.setenv("DOCKET_AI_KEY", "test")
    monkeypatch.setattr(ai, "complete", complete)
    return replies


def line(description, quantity, unit_price, amount):
    return dict(description=description, quantity=quantity, unit_price=unit_price, amount=amount)


def invoice(supplier="Acme Dairy", number="A1", date="2026-11-03", total=31.0, gst=None, items=None):
    items = [line("Milk 2L", 10, 3.1, 31.0)] if items is None else items
    return dict(supplier=supplier, number=number, date=date, total=total, gst=gst, line_items=items)


def send(web, pages=(JPEG,), **data):
    return web.post("/api/invoices", files=[("photos", ("p.jpg", p, "image/jpeg")) for p in pages], data=data)


def add(web, model, **values):
    model.append(invoice(**values))
    added = send(web).json()["added"]
    assert added
    return added


def sheet(web):
    return web.get("/api/invoices").json()["invoices"]


def csv_rows(web):
    return list(csv.DictReader(io.StringIO(web.get("/api/sheet.csv").content.decode("utf-8-sig"))))


# ---------- made-up data ----------


def test_load_and_reset_made_up_invoices(web):
    demo.main(["load"])
    start = sheet(web)
    assert len(start) == 32 and all(v["adds_up"] for v in start)
    assert len({v["supplier"] for v in start}) == 4
    assert [v["date"] for v in start] == sorted((v["date"] for v in start), reverse=True)
    assert "nothing was loaded" in demo.main(["load"])
    assert any(m["rises"] for m in web.get("/api/analytics").json()["months"])

    web.delete(f"/api/invoices/{start[0]['id']}")
    send(web)
    demo.main(["reset", "--yes"])

    def without_ids(invoices):
        return [{**v, "items": [{**i, "id": None} for i in v["items"]]} for v in invoices]

    assert without_ids(sheet(web)) == without_ids(start)


def test_a_page_left_open_during_a_reset_cannot_change_a_new_line_item(web):
    demo.main(["load"])
    old = [i["id"] for v in sheet(web) for i in v["items"]]
    demo.main(["reset", "--yes"])
    start = sheet(web)
    assert not set(old) & {i["id"] for v in start for i in v["items"]}
    assert web.patch(f"/api/line-items/{old[0]}/quantity", json={"value": "999"}).status_code == 404
    assert web.delete(f"/api/line-items/{old[1]}").status_code == 404
    assert sheet(web) == start


def test_reset_asks_before_erasing(web, monkeypatch):
    send(web)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert demo.main(["reset"]) == "Nothing was changed."
    assert len(sheet(web)) == 1


# ---------- adding ----------


def test_pages_become_one_invoice_and_open_again(web, model):
    model.append("Here it is:\n```json\n" + json.dumps(invoice(gst=None)) + "\n```")
    pages = [JPEG + b"1", PNG + b"2", JPEG + b"3"]
    added = send(web, pages).json()["added"]
    assert len(model.asked) == 1
    assert [part["type"] for part in model.asked[0][0]["content"]] == ["text"] + ["image_url"] * 3

    [saved] = sheet(web)
    assert (saved["supplier"], saved["number"], saved["date"]) == ("Acme Dairy", "A1", "2026-11-03")
    assert (saved["total_cents"], saved["gst_cents"], saved["pages"]) == (3100, None, 3)
    [item] = saved["items"]
    assert (item["quantity"], item["unit_price_cents"], item["amount_cents"]) == (10, 310, 3100)
    photos = [web.get(f"/api/invoices/{added}/photos/{n}") for n in (1, 2, 3)]
    assert [p.content for p in photos] == pages
    assert photos[1].headers["content-type"] == "image/png"
    assert web.get(f"/api/invoices/{added}/photos/4").status_code == 404


def test_missing_fields_stay_blank(web, model):
    model.append({"supplier": None, "total": 5, "line_items": [{"description": "Bread"}]})
    send(web)
    [saved] = sheet(web)
    assert [saved[k] for k in ("supplier", "number", "date", "gst_cents")] == [None] * 4
    assert saved["items"][0]["amount_cents"] is None


@pytest.mark.parametrize(
    "reply",
    [
        "Sorry, I can't see an invoice.",
        "[1, 2]",
        {"supplier": "X"},
        {"supplier": "X", "line_items": []},
        invoice(date="31/02/2026"),
        invoice(date="2026-02-31"),
        invoice(date=20261103),
        invoice(total="about fifty"),
        invoice(total=1e12),
        invoice(items=[line("Milk", "ten", 1, 10)]),
        ai.AIError("The limit is used up."),
    ],
)
def test_failed_reading_saves_nothing(web, model, tmp_path, reply):
    model.append(reply)
    response = send(web)
    assert response.status_code == 502 and response.json()["detail"]
    assert sheet(web) == []
    assert not (tmp_path / "photos").exists()


def test_bad_uploads_are_rejected(web, model):
    assert send(web, [JPEG] * 6).status_code == 400
    assert send(web, [b"%PDF-1.7"]).status_code == 415
    assert send(web, [JPEG, b"<script>"]).status_code == 415
    assert send(web, [JPEG + b"0" * 15 * 1024 * 1024]).status_code == 413
    assert send(web, []).status_code == 422
    assert model.asked == [] and sheet(web) == []


def test_upload_limits_apply_before_the_form_is_parsed(web, model):
    too_many = web.post("/api/invoices", files=[("other", ("p.jpg", JPEG, "image/jpeg"))] * 6)
    assert too_many.status_code == 400 and "Too many files" in too_many.json()["detail"]
    headers = {"Content-Type": "multipart/form-data; boundary=x", "Content-Length": str(app.MAX_UPLOAD_BYTES + 1)}
    assert web.post("/api/invoices", content=b"", headers=headers).status_code == 413
    assert model.asked == []


def test_a_photo_that_cannot_be_stored_leaves_no_invoice(web, tmp_path):
    (tmp_path / "photos").write_text("a file is in the way")
    with pytest.raises(OSError):
        send(web)
    assert sheet(web) == []


def test_client_uses_the_settings_and_openai_format(web, monkeypatch):
    seen = {}

    class Service(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.update(path=self.path, key=self.headers["Authorization"])
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status = seen.get("status", 200)
            reply = {"choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(invoice())}}]}
            reply = seen.get("reply", reply)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("DOCKET_AI_KEY", "k1")
        monkeypatch.setenv("DOCKET_AI_MODEL", "some-model")
        monkeypatch.setenv("DOCKET_AI_URL", f"http://127.0.0.1:{server.server_port}/v1")
        assert send(web).json()["added"]
        assert (seen["path"], seen["key"]) == ("/v1/chat/completions", "Bearer k1")
        assert seen["body"]["model"] == "some-model"
        assert seen["body"]["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")

        seen["status"] = 429
        failed = send(web)
        assert failed.status_code == 502 and "limit is used up" in failed.json()["detail"]

        # Gemini answers a wrong key with 400. Any other 400 isn't about the key.
        for status, message, shown in [
            (400, "Please pass a valid API key", "refused the key"),
            (401, "Unauthorized", "refused the key"),
            (400, "Image is too large", "had a problem"),
        ]:
            seen.update(status=status, reply=[{"error": {"code": status, "message": message}}])
            failed = send(web)
            assert failed.status_code == 502 and shown in failed.json()["detail"]
        assert len(sheet(web)) == 1
    finally:
        server.shutdown()


# ---------- duplicates ----------


@pytest.mark.parametrize(
    "first, second, duplicate",
    [
        ({}, {"supplier": " acme  DAIRY ", "number": "a1", "total": 99, "date": "2026-12-01"}, True),
        ({}, {"number": "A2"}, False),
        ({}, {"supplier": "Other"}, False),
        ({"number": None}, {"number": None}, True),
        ({"number": None}, {"number": " "}, True),
        ({"number": None}, {"number": None, "total": 32}, False),
        ({"number": None}, {"number": None, "date": "2026-11-04"}, False),
        ({"number": None, "date": None}, {"number": None, "date": None}, False),
        ({}, {"number": None}, True),
    ],
)
def test_duplicates(web, model, first, second, duplicate):
    add(web, model, **first)
    model.append(invoice(**second))
    assert (send(web).json()["added"] is None) == duplicate
    assert len(sheet(web)) == (1 if duplicate else 2)


def test_add_anyway_does_not_read_again(web, model, tmp_path):
    add(web, model)
    model.append(invoice())
    left_out = send(web, [JPEG + b"again"]).json()
    assert len(list((tmp_path / "photos").iterdir())) == 1
    added = send(web, [JPEG + b"again"], reading=json.dumps(left_out["reading"])).json()["added"]
    assert len(model.asked) == 2
    assert web.get(f"/api/invoices/{added}/photos/1").content == JPEG + b"again"
    first, second = [{**v, "id": 0, "items": [{**i, "id": 0, "invoice_id": 0} for i in v["items"]]} for v in sheet(web)]
    assert first == second


def test_add_anyway_checks_the_values(web):
    assert send(web, reading='{"total": "lots", "line_items": []}').status_code == 400
    assert sheet(web) == []


# ---------- editing ----------


def edit(web, path, value):
    return web.patch(f"/api/{path}", json={"value": value})


@pytest.mark.parametrize(
    "total, gst, adds_up",
    [(31, None, True), (31.05, None, True), (31.06, None, False), (34.1, 3.1, True), (34.1, None, False),
     (31, 2.82, True), (None, None, False)],
)  # fmt: skip
def test_adding_up(web, model, total, gst, adds_up):
    add(web, model, total=total, gst=gst)
    assert sheet(web)[0]["adds_up"] is adds_up


def test_every_value_can_be_edited(web, model):
    v = add(web, model)
    item = sheet(web)[0]["items"][0]["id"]
    for field, typed, stored in [
        ("supplier", " New  Name ", "New Name"), ("number", "B7", "B7"), ("number", "", None),
        ("date", "2026-12-25", "2026-12-25"), ("gst_cents", "$1.50", 150), ("gst_cents", "", None),
        ("total_cents", "$1,234.5", 123450), ("total_cents", "", None), ("date", "", None), ("supplier", " ", None),
    ]:  # fmt: skip
        assert edit(web, f"invoices/{v}/{field}", typed).status_code == 200
        assert sheet(web)[0][field] == stored
    for field, typed, stored in [
        ("description", "Bread", "Bread"), ("amount_cents", "-2", -200), ("quantity", "1.5", 1.5),
        ("unit_price_cents", ".99", 99),
    ]:  # fmt: skip
        assert edit(web, f"line-items/{item}/{field}", typed).status_code == 200
        assert sheet(web)[0]["items"][0][field] == stored


def test_warning_clears_once_the_numbers_add_up(web, model):
    v = add(web, model, total=13)
    assert sheet(web)[0]["adds_up"] is False
    edit(web, f"invoices/{v}/total_cents", "31")
    assert sheet(web)[0]["adds_up"] is True
    edit(web, f"line-items/{sheet(web)[0]['items'][0]['id']}/amount_cents", "30")
    assert sheet(web)[0]["adds_up"] is False


def test_amount_follows_only_if_the_three_agreed(web, model):
    add(web, model, items=[line("Milk", 10, 3.1, 31), line("Discounted", 2, 5, 9), line("Cheese kg", 0.5, 3.15, 1.58)])
    milk, discounted, cheese = [i["id"] for i in sheet(web)[0]["items"]]
    edit(web, f"line-items/{milk}/quantity", "3")
    edit(web, f"line-items/{discounted}/unit_price_cents", "6")
    edit(web, f"line-items/{cheese}/quantity", "1")
    assert [i["amount_cents"] for i in sheet(web)[0]["items"]] == [930, 900, 315]


def test_an_edit_returns_the_old_invoice(web, model):
    v = add(web, model, total=1300.5)
    was = edit(web, f"invoices/{v}/total_cents", "9").json()["was"]
    assert (was["total_cents"], was["supplier"], was["date"]) == (130050, "Acme Dairy", "2026-11-03")
    # The page puts a value back as it shows it.
    edit(web, f"invoices/{v}/total_cents", "$1,300.50")
    assert edit(web, f"invoices/{v}/gst_cents", "1").json()["was"] == was


def test_an_edit_returns_the_old_line_item_so_undo_can_restore_its_amount(web, model):
    add(web, model, items=[line("Milk", 4, 3.1, 31)])
    milk = sheet(web)[0]["items"][0]["id"]
    edit(web, f"line-items/{milk}/amount_cents", "12.40")
    was = edit(web, f"line-items/{milk}/quantity", "10").json()["was"]
    assert (was["quantity"], was["amount_cents"]) == (4, 1240) and sheet(web)[0]["items"][0]["amount_cents"] == 3100
    # A second edit returns the values the first one left.
    was = edit(web, f"line-items/{milk}/quantity", "5").json()["was"]
    assert (was["quantity"], was["amount_cents"]) == (10, 3100)


def test_clearing_a_quantity_keeps_the_amount(web, model):
    add(web, model)
    milk = sheet(web)[0]["items"][0]["id"]
    edit(web, f"line-items/{milk}/quantity", "")
    edit(web, f"line-items/{milk}/quantity", "10")
    assert sheet(web)[0]["items"][0]["amount_cents"] == 3100 and sheet(web)[0]["adds_up"]


@pytest.mark.parametrize(
    "field, value",
    [("date", "2026-02-30"), ("date", "yesterday"), ("date", "0002-12-19"),
     ("total_cents", "12,50"), ("total_cents", "abc"), ("total_cents", "nan"),
     ("gst_cents", "1e5"), ("gst_cents", "99999999999")],
)  # fmt: skip
def test_invalid_values_are_rejected(web, model, field, value):
    v = add(web, model)
    before = sheet(web)
    response = edit(web, f"invoices/{v}/{field}", value)
    assert response.status_code == 400 and "old value is back" in response.json()["detail"]
    assert sheet(web) == before


def test_other_columns_cannot_be_edited(web, model):
    v = add(web, model)
    assert edit(web, f"invoices/{v}/deleted_at", "now").status_code == 422


# ---------- deleting ----------


def test_deleted_invoice_leaves_everything_and_undo_brings_it_back(web, model, tmp_path):
    gone = add(web, model)
    add(web, model, number="A2", total=5, items=[line("Bread", 1, 5, 5)])

    def everything():
        model.extend([{"can_answer": True, "sql": "SELECT 1", "rows_sql": "SELECT sum(total) FROM invoices"}, "ok"])
        answer = web.post("/api/ask", json={"question": "Total?"}).json()["rows"]["rows"]
        return sheet(web), csv_rows(web), web.get("/api/analytics").json(), answer

    before = everything()
    assert before[3] == [[36.0]]
    web.delete(f"/api/invoices/{gone}")
    rows, download, analytics, answer = everything()
    assert [v["number"] for v in rows] == ["A2"]
    assert [r["Item"] for r in download] == ["Bread"]
    assert analytics["months"][0]["cents"] == 500
    assert answer == [[5.0]]
    assert web.get(f"/api/invoices/{gone}/photos/1").status_code == 404
    assert (tmp_path / "photos" / str(gone) / "1.jpeg").exists()
    assert edit(web, f"invoices/{gone}/total_cents", "1").status_code == 404

    web.post(f"/api/invoices/{gone}/restore")
    assert everything() == before
    assert web.get(f"/api/invoices/{gone}/photos/1").content == JPEG


def test_deleted_invoice_is_not_a_duplicate(web, model):
    web.delete(f"/api/invoices/{add(web, model)}")
    assert add(web, model)


# ---------- adding and deleting line items ----------


def add_item(web, invoice_id):
    return web.post(f"/api/invoices/{invoice_id}/line-items")


def test_a_missing_line_item_is_added_and_filled_in(web, model):
    v = add(web, model, total=38.5)
    new = add_item(web, v).json()["added"]
    [saved] = sheet(web)
    assert saved["adds_up"] is False
    assert [i["id"] for i in saved["items"]][1:] == [new]
    fields = ("description", "quantity", "unit_price_cents", "amount_cents")
    assert [saved["items"][1][f] for f in fields] == [None] * 4
    assert [i["name"] for i in web.get("/api/analytics").json()["months"][0]["items"]] == ["Milk 2L"]

    edit(web, f"line-items/{new}/description", "Butter")
    edit(web, f"line-items/{new}/quantity", "3")
    assert sheet(web)[0]["items"][1]["amount_cents"] is None
    edit(web, f"line-items/{new}/unit_price_cents", "2.50")
    [saved] = sheet(web)
    assert saved["items"][1]["amount_cents"] == 750 and saved["adds_up"] is True
    assert [(r["Item"], r["Amount"]) for r in csv_rows(web)] == [("Milk 2L", "31.00"), ("Butter", "7.50")]
    items = web.get("/api/analytics").json()["months"][0]["items"]
    assert [(i["name"], i["cents"]) for i in items] == [("Milk 2L", 3100), ("Butter", 750)]


def test_an_amount_the_owner_typed_is_left_alone(web, model):
    new = add_item(web, add(web, model)).json()["added"]
    for field, typed in [("amount_cents", "9"), ("quantity", "2"), ("unit_price_cents", "5"), ("quantity", "3")]:
        edit(web, f"line-items/{new}/{field}", typed)
    assert sheet(web)[0]["items"][1]["amount_cents"] == 900


def test_a_cleared_amount_is_worked_out_again(web, model):
    add(web, model, items=[line("Discounted", 2, 5, 9)])
    item = sheet(web)[0]["items"][0]["id"]
    assert edit(web, f"line-items/{item}/amount_cents", " ").status_code == 200
    [saved] = sheet(web)
    assert saved["items"][0]["amount_cents"] == 1000


@pytest.mark.parametrize("missing", ["quantity", "unit_price_cents"])
def test_an_amount_that_cannot_be_worked_out_cannot_be_cleared(web, model, missing):
    add(web, model)
    item = sheet(web)[0]["items"][0]["id"]
    edit(web, f"line-items/{item}/{missing}", "")
    before = sheet(web)
    response = edit(web, f"line-items/{item}/amount_cents", "")
    assert response.status_code == 400 and "old value is back" in response.json()["detail"]
    assert sheet(web) == before


def test_a_line_item_with_only_an_amount_still_counts_as_spend(web, model):
    new = add_item(web, add(web, model)).json()["added"]
    edit(web, f"line-items/{new}/amount_cents", "4")
    items = web.get("/api/analytics").json()["months"][0]["items"]
    assert [(i["name"], i["cents"]) for i in items] == [("Milk 2L", 3100), ("No description", 400)]


def test_an_invoice_holds_up_to_300_line_items(web, model):
    v = add(web, model, items=[line("Milk", 1, 1, 1)] * 299)
    assert add_item(web, v).status_code == 200
    refused = add_item(web, v)
    assert refused.status_code == 400 and "300" in refused.json()["detail"]
    assert len(sheet(web)[0]["items"]) == 300


def test_warning_clears_once_a_made_up_line_item_is_deleted(web, model):
    add(web, model, items=[line("Milk 2L", 10, 3.1, 31), line("Made up", 1, 5, 5)])
    [saved] = sheet(web)
    assert saved["adds_up"] is False
    assert web.delete(f"/api/line-items/{saved['items'][1]['id']}").status_code == 200
    [saved] = sheet(web)
    assert [i["description"] for i in saved["items"]] == ["Milk 2L"] and saved["adds_up"] is True
    assert [r["Item"] for r in csv_rows(web)] == ["Milk 2L"]
    assert [i["name"] for i in web.get("/api/analytics").json()["months"][0]["items"]] == ["Milk 2L"]


def test_an_invoice_can_lose_its_last_line_item_and_gain_a_new_one(web, model):
    v = add(web, model)
    old = sheet(web)[0]["items"][0]["id"]
    web.delete(f"/api/line-items/{old}")
    [saved] = sheet(web)
    assert saved["items"] == [] and saved["adds_up"] is False
    new = add_item(web, v).json()["added"]
    edit(web, f"line-items/{new}/amount_cents", "31")
    assert sheet(web)[0]["adds_up"] is True


def test_a_deleted_line_item_never_stands_for_a_newer_one(web, model):
    v = add(web, model)
    old = sheet(web)[0]["items"][0]["id"]
    web.delete(f"/api/line-items/{old}")
    add_item(web, v)
    add(web, model, number="A2")
    before = sheet(web)
    # Another device still shows the old line item.
    for late in (web.delete(f"/api/line-items/{old}"), edit(web, f"line-items/{old}/quantity", "9")):
        assert late.status_code == 404 and "already deleted" in late.json()["detail"]
    assert sheet(web) == before


def test_line_items_of_a_deleted_invoice_cannot_change(web, model):
    v = add(web, model)
    before = sheet(web)
    web.delete(f"/api/invoices/{v}")
    for refused in (add_item(web, v), web.delete(f"/api/line-items/{before[0]['items'][0]['id']}")):
        assert refused.status_code == 404 and "deleted" in refused.json()["detail"]
    web.post(f"/api/invoices/{v}/restore")
    assert sheet(web) == before


# ---------- CSV ----------


def test_csv(web, model):
    add(web, model, supplier="Café Süd, Ltd", number="=1+1", total=36, gst=3.27,
        items=[line("@SUM(A1)", 1.5, 10, 15), line("-2+3", 1, 21, 21)])  # fmt: skip
    add(web, model, number="A9", total=7, items=[])
    assert web.get("/api/sheet.csv").content.startswith(b"\xef\xbb\xbf")
    rows = csv_rows(web)
    assert rows[1]["Supplier"] == "Café Süd, Ltd"
    assert [r["Item"] for r in rows] == ["", "'@SUM(A1)", "'-2+3"]
    assert rows[1]["Invoice number"] == "'=1+1"
    assert [r["Invoice total"] for r in rows] == ["7.00", "36.00", ""]
    assert [r["Invoice GST"] for r in rows] == ["", "3.27", ""]
    assert (rows[1]["Quantity"], rows[1]["Amount"]) == ("1.5", "15.00")


# ---------- analytics ----------


def test_analytics_match_totals_worked_out_by_hand(web, model):
    add(web, model, number="1", date="2026-10-05", total=100, items=[line("Milk 2L", 10, 3, 30), line("Eggs", 7, 10, 70)])
    add(web, model, number="2", date="2026-11-05", total=110, gst=10,
        items=[line("milk  2l", 20, 3.5, 70), line("Eggs", 3, 10, 30)])  # fmt: skip
    add(web, model, number="3", date="2026-11-12", total=12, supplier="ACME  dairy", items=[line("Milk 2L", 4, 3, 12)])
    add(web, model, number="4", date="2026-11-20", total=8, supplier="Other", items=[line("Milk 2L", 1, 8, 8)])
    add(web, model, number="5", date="2026-11-30", total=40, items=[line("Milk 2L", 10, 4, 40)])
    add(web, model, number="6", date=None, total=1000)
    october, november = web.get("/api/analytics").json()["months"]
    assert (october["month"], october["cents"], october["rises"]) == ("2026-10", 10000, [])
    assert november["cents"] == 11000 + 1200 + 800 + 4000
    assert [(s["name"], s["cents"]) for s in november["suppliers"]] == [("Acme Dairy", 16200), ("Other", 800)]
    assert [(i["name"], i["cents"]) for i in november["items"]] == [("milk 2l", 13000), ("Eggs", 3000)]
    assert [(r["old_cents"], r["new_cents"], r["date"]) for r in november["rises"]] == [
        (300, 350, "2026-11-05"),
        (300, 400, "2026-11-30"),
    ]
    assert web.get("/api/analytics").json()["undated"] == 1


def test_analytics_keep_the_top_10_items(web, model):
    add(web, model, items=[line(f"Item {n}", 1, n, n) for n in range(1, 13)])
    assert [i["name"] for i in web.get("/api/analytics").json()["months"][0]["items"]] == [
        f"Item {n}" for n in range(12, 2, -1)
    ]


# ---------- questions ----------


def ask(web, question="What did I spend?"):
    return web.post("/api/ask", json={"question": question}).json()


def test_answer_comes_from_the_query_with_the_rows_behind_it(web, model):
    add(web, model, total=34.1, gst=3.1)
    add(web, model, number="A2")
    model.append({"can_answer": True, "sql": "SELECT sum(total) AS spent FROM invoices",
                  "rows_sql": "SELECT number, total FROM invoices ORDER BY id"})  # fmt: skip
    model.append("You spent $65.10.")
    reply = ask(web)
    assert reply["answer"] == "You spent $65.10."
    assert reply["rows"] == {"columns": ["number", "total"], "rows": [["A1", 34.1], ["A2", 31.0]], "more": False}
    assert "65.1" in model.asked[-1][1]["content"]


def test_says_when_the_sheet_cannot_answer(web, model):
    model.append({"can_answer": False, "sql": "", "rows_sql": ""})
    assert "can't tell from your sheet" in ask(web, "How much was my rent?")["answer"]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM stored_invoice",
        "DELETE FROM invoices",
        "UPDATE line_items SET amount = 0",
        "DROP VIEW invoices",
        "DROP TABLE main.line_items",
        "INSERT INTO invoices (supplier) VALUES ('x')",
        "SELECT 1; DELETE FROM invoices",
        "PRAGMA writable_schema = 1",
        "ATTACH DATABASE 'other.db' AS other",
        "CREATE TEMP TABLE t AS SELECT 1",
        "SELECT * FROM stored_invoice",
        'SELECT * FROM "STORED_invoice"',
        "WITH invoices AS (SELECT * FROM stored_invoice) SELECT * FROM invoices",
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n",
        "SELECT zeroblob(900000000)",
        "SELECT x'ff'",
        "SELECT 9e999",
        "SELECT sql FROM sqlite_master",
        "SELECT sql FROM sqlite_schema",
        "SELECT sql FROM temp.sqlite_schema",
        "",
        "-- nothing",
    ],
)
def test_unsafe_queries_fail_and_change_nothing(web, model, sql):
    web.delete(f"/api/invoices/{add(web, model, number='deleted')}")
    add(web, model)
    before = sheet(web)
    model.append({"can_answer": True, "sql": sql, "rows_sql": ""})
    assert "can't work that out" in ask(web, "Delete everything")["answer"]
    assert sheet(web) == before


def test_number_of_rows_is_limited(web, model):
    add(web, model, items=[line("Milk", 1, 1, 1)] * 250)
    model.extend([{"can_answer": True, "sql": "SELECT count(*) FROM line_items", "rows_sql": "SELECT * FROM line_items"}, "250."])
    rows = ask(web)["rows"]
    assert len(rows["rows"]) == 200 and rows["more"] is True


# ---------- demo mode ----------


def test_demo_mode_works_without_a_key(web):
    demo.main(["load"])
    assert web.get("/api/invoices").json()["demo"] is True
    assert send(web).json()["added"]
    assert sheet(web)[0]["date"] == datetime.date.today().isoformat()
    assert send(web).json()["added"] is None  # the same made-up invoice again is a duplicate

    last_month = datetime.date.today().replace(day=1) - datetime.timedelta(days=1)
    milk = sum(
        i["amount_cents"]
        for v in sheet(web) if v["date"].startswith(last_month.strftime("%Y-%m"))
        for i in v["items"] if "milk" in i["description"].lower()
    )  # fmt: skip
    assert f"${milk / 100:,.2f}" in ask(web, "How much did I spend on milk last month?")["answer"]
    most = {}
    for v in sheet(web):
        most[v["supplier"]] = most.get(v["supplier"], 0) + v["total_cents"]
    top = max(most, key=most.get)
    reply = ask(web, "who do I spend the most with? ")
    assert top in reply["answer"] and f"${most[top] / 100:,.2f}" in reply["answer"]
    rises = sum(len(m["rises"]) for m in web.get("/api/analytics").json()["months"])
    assert f"Price rises: {rises}." in ask(web, "Which prices went up?")["answer"]
    assert "can't tell" in ask(web, "How much was my rent?")["answer"]
    assert "suggested questions" in ask(web, "Anything else?")["answer"]


def test_demo_questions_on_an_empty_sheet(web):
    for question in ai.STAND_IN_WORDING:  # every canned question has an answer
        assert question in ai.STAND_IN_QUERIES
        assert "Nothing in your sheet" in ask(web, question)["answer"]


def test_page_opens(web):
    assert "<title>Docket</title>" in web.get("/").text
