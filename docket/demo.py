"""Made-up invoices.  python -m docket.demo load | reset"""

import datetime
import shutil
import sys

from . import db
from .ai import Reading

# Each item: description, usual quantity, quantity step, price, later price, the invoice it rises on (0 is never).
# `ago` is how many days before today the last invoice is dated.
PLAN = [
    dict(supplier="Northside Dairy", prefix="ND", first=4410, ago=1, every=7, count=12, gst=False, items=[
        ("Full cream milk 2L", 40, 2, 310, 355, 7),
        ("Oat milk 1L", 24, 2, 340, 340, 0),
        ("Butter 500g", 8, 1, 690, 725, 5),
    ]),
    dict(supplier="Riverbend Coffee", prefix="RC", first=871, ago=3, every=14, count=6, gst=False, items=[
        ("House blend beans 1kg", 14, 1, 2700, 2950, 3),
        ("Decaf beans 1kg", 3, 1, 3100, 3100, 0),
    ]),
    dict(supplier="Harvest Lane Produce", prefix="HL", first=20518, ago=5, every=7, count=11, gst=False, items=[
        ("Avocados tray", 3, 1, 3200, 3200, 0),
        ("Tomatoes 5kg", 4, 1, 1850, 1790, 6),
        ("Free range eggs 15 dozen", 3, 1, 7200, 7650, 8),
        ("Baby spinach 1kg", 5, 1, 1100, 1100, 0),
    ]),
    dict(supplier="Corner Packaging", prefix="CP", first=336, ago=12, every=28, count=3, gst=True, items=[
        ("Takeaway cups 8oz, box 1000", 2, 0, 9800, 9800, 0),
        ("Napkins, carton", 1, 0, 4250, 4250, 0),
        ("Lids, box 1000", 2, 0, 5400, 5400, 0),
    ]),
]  # fmt: skip


def made_up(today: datetime.date) -> list[Reading]:
    """The same invoices every time, with dates that end just before today."""
    readings = []
    for p in PLAN:
        for n in range(p["count"]):
            lines = []
            for j, (description, usual, step, price, later, rises_on) in enumerate(p["items"]):
                quantity = usual + ((n * 7 + j * 3) % 5 - 2) * step
                lines.append((description, quantity, later if rises_on and n >= rises_on else price))
            net = sum(quantity * price for _, quantity, price in lines)
            gst = net // 10 if p["gst"] else 0
            readings.append(
                Reading(
                    supplier=p["supplier"],
                    number=f"{p['prefix']}-{p['first'] + n}",
                    date=today - datetime.timedelta(days=p["ago"] + p["every"] * (p["count"] - 1 - n)),
                    gst=gst / 100,
                    total=(net + gst) / 100,
                    line_items=[
                        {"description": d, "quantity": q, "unit_price": c / 100, "amount": q * c / 100}
                        for d, q, c in lines
                    ],
                )
            )
    return sorted(readings, key=lambda r: r.date)


def load(conn) -> int:
    readings = made_up(datetime.date.today())
    for reading in readings:
        db.add_invoice(conn, reading)
    return len(readings)


def main(args: list[str]) -> str:
    if args not in (["load"], ["reset"], ["reset", "--yes"]):
        return "Usage: python -m docket.demo load | reset [--yes]"
    with db.connect() as conn:
        saved = conn.execute("SELECT count(*) FROM stored_invoice").fetchone()[0]
        if args == ["load"]:
            if saved:
                return "The sheet already has invoices, so nothing was loaded. Use reset to start again."
            return f"Loaded {load(conn)} made-up invoices."
    if saved and "--yes" not in args:
        print(f"This erases all {saved} invoices in {db.data_dir()}, including real ones, and their photos.")
        if input("Type yes to go ahead: ").strip().lower() != "yes":
            return "Nothing was changed."
    with db.connect() as conn:
        for (item_id,) in conn.execute("SELECT id FROM stored_line_item").fetchall():
            db.delete_line_item(conn, item_id)  # keeps each id from being used again
        conn.execute("DELETE FROM stored_invoice")
        count = load(conn)
    shutil.rmtree(db.data_dir() / "photos", ignore_errors=True)
    return f"Reset to {count} made-up invoices."


if __name__ == "__main__":
    print(main(sys.argv[1:]))
