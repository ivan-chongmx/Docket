"""The web API and the page."""

import csv
import io
import sqlite3
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError

from . import ai, analytics, db

MAX_PAGES = 5
MAX_PHOTO_MB = 15
# One spare MB for the reading and the form itself.
MAX_UPLOAD_BYTES = (MAX_PAGES * MAX_PHOTO_MB + 1) * 1024 * 1024

app = FastAPI(title="Docket")


@app.exception_handler(ai.AIError)
def ai_error(_, error: ai.AIError):
    return JSONResponse({"detail": str(error)}, status_code=502)


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(Path(__file__).parent / "page.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/invoices")
def sheet():
    with db.connect() as conn:
        return {"demo": ai.demo_mode(), "invoices": db.list_invoices(conn)}


# ---------- adding ----------


def image_type(content: bytes) -> str | None:
    if content.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return None


def check_photos(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    photos = []
    for f in files:
        content = f.file.read(MAX_PHOTO_MB * 1024 * 1024 + 1)
        if len(content) > MAX_PHOTO_MB * 1024 * 1024:
            raise HTTPException(413, f"Each photo can be up to {MAX_PHOTO_MB} MB.")
        kind = image_type(content)
        if not kind:
            raise HTTPException(415, "Photos need to be JPEG, PNG or WebP files.")
        photos.append((kind, content))
    return photos


# These limits stop an upload while it arrives. check_photos only runs once it is all on disk.
@app.post("/api/invoices", max_body_size=MAX_UPLOAD_BYTES, form_limits={"max_files": MAX_PAGES})
def add(photos: Annotated[list[UploadFile], File()], reading: Annotated[str | None, Form()] = None):
    """Read the photos and save one invoice. A duplicate is returned and not saved.
    "Add anyway" sends that `reading` back with the photos, so they aren't read again."""
    pages = check_photos(photos)
    if reading is None:
        read = ai.read_invoice(pages)
    else:
        try:
            read = ai.Reading.model_validate_json(reading)
        except ValidationError:
            raise HTTPException(400, "Those invoice values aren't valid.") from None
    with db.connect() as conn:
        if reading is None and db.is_duplicate(conn, read):
            return {"added": None, "reading": read}
        return {"added": db.add_invoice(conn, read, pages)}


@app.get("/api/invoices/{invoice_id}/photos/{page}")
def photo(invoice_id: int, page: int):
    with db.connect() as conn:
        known = conn.execute("SELECT 1 FROM invoices WHERE id = ? AND pages >= ?", (invoice_id, page)).fetchone()
    found = next(db.photo_folder(invoice_id).glob(f"{page}.*"), None) if known else None
    if not found:
        raise HTTPException(404, "That photo isn't here.")
    return FileResponse(found, media_type=f"image/{found.suffix[1:]}", headers={"X-Content-Type-Options": "nosniff"})


# ---------- editing ----------


class Edit(BaseModel):
    value: str = Field(max_length=300)


InvoiceField = Literal["supplier", "number", "date", "gst_cents", "total_cents"]
ItemField = Literal["description", "quantity", "unit_price_cents", "amount_cents"]
ITEM_GONE = "That line item or its invoice was already deleted."


def parse(field: str, text: str):
    """Turn what the owner typed into the stored value, or explain why it isn't valid. Blank clears it."""
    try:
        if field == "date":
            date = ai.parse_date(text)
            return date and date.isoformat()
        if field == "quantity":
            number = ai.parse_number(text)
            return None if number is None else float(number)
        if field.endswith("_cents"):
            return db.cents(ai.parse_number(text))
        return " ".join(text.split()) or None
    except ValueError as error:
        raise HTTPException(400, f"{error} The old value is back.") from None


@app.patch("/api/invoices/{invoice_id}/{field}")
def edit_invoice(invoice_id: int, field: InvoiceField, edit: Edit):
    """Save one value. Undo needs `was`, the invoice before the edit."""
    value = parse(field, edit.value)
    with db.connect() as conn:
        old = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if not old:
            raise HTTPException(404, "That invoice was deleted.")
        conn.execute(f"UPDATE stored_invoice SET {field} = ? WHERE id = ?", (value, invoice_id))
        db.check_sums(conn, invoice_id)
    return {"was": dict(old)}


@app.patch("/api/line-items/{item_id}/{field}")
def edit_line_item(item_id: int, field: ItemField, edit: Edit):
    """Save one value. Undo needs `was`, the line item before the edit, because its amount can change too."""
    value = parse(field, edit.value)
    with db.connect() as conn:
        old = conn.execute("SELECT * FROM line_items WHERE id = ?", (item_id,)).fetchone()
        if not old:
            raise HTTPException(404, ITEM_GONE)
        if field == "amount_cents" and value is None:
            value = db.line_amount(old["quantity"], old["unit_price_cents"])
            if value is None:
                raise HTTPException(400, "A line item needs an amount. The old value is back.")
        conn.execute(f"UPDATE stored_line_item SET {field} = ? WHERE id = ?", (value, item_id))
        if field in ("quantity", "unit_price_cents"):
            agreed = db.line_amount(old["quantity"], old["unit_price_cents"])
            new = {**dict(old), field: value}
            amount = db.line_amount(new["quantity"], new["unit_price_cents"])
            if amount is not None and old["amount_cents"] in (None, agreed):
                conn.execute("UPDATE stored_line_item SET amount_cents = ? WHERE id = ?", (amount, item_id))
        db.check_sums(conn, old["invoice_id"])
    return {"was": dict(old)}


@app.post("/api/invoices/{invoice_id}/line-items")
def add_line_item(invoice_id: int):
    """Add a blank line item. The owner fills it in with edit_line_item."""
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM invoices WHERE id = ?", (invoice_id,)).fetchone():
            raise HTTPException(404, "That invoice was deleted.")
        count = conn.execute("SELECT count(*) FROM line_items WHERE invoice_id = ?", (invoice_id,)).fetchone()[0]
        if count >= db.MAX_LINE_ITEMS:
            raise HTTPException(400, f"An invoice holds up to {db.MAX_LINE_ITEMS} line items.")
        added = db.add_line_item(conn, invoice_id)
        db.check_sums(conn, invoice_id)
    return {"added": added}


# ---------- deleting ----------


@app.delete("/api/line-items/{item_id}")
def delete_line_item(item_id: int):
    """Delete the line item for good."""
    with db.connect() as conn:
        item = conn.execute("SELECT invoice_id FROM line_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(404, ITEM_GONE)
        db.delete_line_item(conn, item_id)
        db.check_sums(conn, item["invoice_id"])
    return {"ok": True}


@app.delete("/api/invoices/{invoice_id}")
def delete(invoice_id: int):
    """Mark the invoice as deleted. Its line items and photos are kept for Undo."""
    with db.connect() as conn:
        conn.execute("UPDATE stored_invoice SET deleted_at = datetime('now') WHERE id = ?", (invoice_id,))
    return {"ok": True}


@app.post("/api/invoices/{invoice_id}/restore")
def restore(invoice_id: int):
    with db.connect() as conn:
        if not conn.execute("UPDATE stored_invoice SET deleted_at = NULL WHERE id = ?", (invoice_id,)).rowcount:
            raise HTTPException(404, "That invoice isn't here.")
    return {"ok": True}


# ---------- CSV, analytics, questions ----------


def harmless(text: str | None) -> str:
    """A spreadsheet runs a cell that starts like a formula, so make it plain text."""
    text = text or ""
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


@app.get("/api/sheet.csv")
def download():
    def dollars(c):
        return "" if c is None else f"{c / 100:.2f}"

    out = io.StringIO()
    write = csv.writer(out).writerow
    write("Date,Supplier,Invoice number,Item,Quantity,Unit price,Amount,Invoice GST,Invoice total".split(","))
    with db.connect() as conn:
        invoices = db.list_invoices(conn)
    for v in invoices:
        # GST and the total go on the invoice's first row only, so adding up the column counts them once.
        once = [dollars(v["gst_cents"]), dollars(v["total_cents"])]
        heading = [v["date"] or "", harmless(v["supplier"]), harmless(v["number"])]
        for i in v["items"]:
            quantity = "" if i["quantity"] is None else f"{i['quantity']:.10g}"
            amounts = [quantity, dollars(i["unit_price_cents"]), dollars(i["amount_cents"])]
            write([*heading, harmless(i["description"]), *amounts, *once])
            once = ["", ""]
        if not v["items"]:
            write([*heading, "", "", "", "", *once])
    # The utf-8-sig mark makes Excel read accented letters correctly.
    return Response(
        out.getvalue().encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="docket.csv"'},
    )


@app.get("/api/analytics")
def analytics_by_month():
    with db.connect() as conn:
        return analytics.by_month(conn)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@app.post("/api/ask")
def ask(body: Question):
    query = ai.write_query(body.question)
    if not query.can_answer:
        if ai.demo_mode() and db.norm(body.question) not in ai.STAND_IN_QUERIES:
            return {"answer": "In demo mode I can only answer the suggested questions.", "rows": None}
        return {"answer": "I can't tell from your sheet. It only holds your supplier invoices.", "rows": None}
    try:
        result = db.run_query(query.sql)
    except sqlite3.Error:
        return {"answer": "I can't work that out from your sheet. Try asking it another way.", "rows": None}
    try:
        rows = db.run_query(query.rows_sql)
    except sqlite3.Error:
        rows = None
    return {"answer": ai.word_answer(body.question, result), "rows": rows}
