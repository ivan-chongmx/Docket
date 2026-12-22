from .db import norm


def ranked(amounts: list[tuple[str | None, int | None]], blank: str) -> list[dict]:
    """Add up the amounts for each name, ignoring case and extra spaces, largest first."""
    totals = {}
    for name, amount in amounts:
        entry = totals.setdefault(norm(name), {"name": name or blank, "cents": 0})
        entry["cents"] += amount or 0
    return sorted(totals.values(), key=lambda e: -e["cents"])


def price_rises(items) -> list[dict]:
    """Compare each unit price with the supplier's previous invoice for the same item. Items come oldest first."""
    rises, last = [], {}
    for i in items:
        if not i["date"] or not i["description"] or (i["unit_price_cents"] or 0) <= 0:
            continue
        key = norm(i["supplier"]), norm(i["description"])
        before = last.get(key)
        if before and before["invoice_id"] == i["invoice_id"]:
            continue  # the item is on the same invoice twice
        if before and i["unit_price_cents"] > before["unit_price_cents"]:
            rises.append(
                {
                    "name": i["description"],
                    "supplier": i["supplier"],
                    "date": i["date"],
                    "old_cents": before["unit_price_cents"],
                    "new_cents": i["unit_price_cents"],
                }
            )
        last[key] = i
    return rises


def by_month(conn) -> dict:
    invoices = conn.execute("SELECT * FROM invoices").fetchall()
    items = conn.execute("SELECT * FROM line_items ORDER BY date, invoice_id, id").fetchall()
    rises = price_rises(items)
    months = []
    for month in sorted({v["date"][:7] for v in invoices if v["date"]}):
        mine = [v for v in invoices if (v["date"] or "").startswith(month)]
        bought = [
            i for i in items
            if (i["date"] or "").startswith(month) and (i["description"] or i["amount_cents"] is not None)
        ]  # fmt: skip
        months.append(
            {
                "month": month,
                "cents": sum(v["total_cents"] or 0 for v in mine),
                "suppliers": ranked([(v["supplier"], v["total_cents"]) for v in mine], "No supplier"),
                "items": ranked([(i["description"], i["amount_cents"]) for i in bought], "No description")[:10],
                "rises": [r for r in rises if r["date"].startswith(month)],
            }
        )
    return {"months": months, "undated": sum(not v["date"] for v in invoices)}
