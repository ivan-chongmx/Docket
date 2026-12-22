"""Score the model's readings against known answers from a public dataset.

    python -m docket.evaluate sample           download the dataset and pick the photos
    python -m docket.evaluate run practice     read the photos that have no saved reading yet
    python -m docket.evaluate score practice   print the scores
    python -m docket.evaluate chart            draw the test scores of the first and last prompts in docs/

`run` and `score` need the AI settings: add --env-file .env after `uv run`. The set is
`practice` or `test`. Everything is kept in DOCKET_DATA/eval, out of the repo."""

import ast
import csv
import datetime
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import ai, db
from .app import image_type

DATASET = "https://huggingface.co/datasets/mychen76/invoices-and-receipts_ocr_v1/resolve/refs%2Fconvert%2Fparquet/default/{split}/0000.parquet"
SPLITS = ("train", "valid", "test")
RECEIPTS, INVOICES, PRACTICE_SHARE = 100, 50, 1 / 3
SEED = 12
GAP_SECONDS = 5  # the free Gemini tier allows 15 requests a minute
LIMIT_WAIT_SECONDS = 60
FIRST_PROMPT = "69c94692"  # the hash of READ_PROMPT before issue #13 changed it
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def home():
    return db.data_dir() / "eval"


# ---------- the dataset's answers, in Docket's form ----------


def squash(text: str | None) -> str:
    """Ignore case, spacing and punctuation. The receipts' answers have their spaces removed."""
    return re.sub(r"[\W_]", "", (text or "").casefold())


def money(text) -> int | None:
    """Cents from "$1,234.50", "889,20" or "1 019,94". The invoices use a comma for decimals."""
    s = re.sub(r"[^\d.,-]", "", str(text or ""))
    if re.search(r",\d\d$", s):
        s = s.replace(".", "").replace(",", ".")
    try:
        return db.cents(Decimal(s.replace(",", "")))
    except InvalidOperation:
        return None


def answer_date(text: str | None) -> tuple[datetime.date | None, bool]:
    """(date, readable). The date is None when day and month could be swapped, as in 03/04/2015."""
    t = (text or "").casefold()
    if not t.strip():
        return None, True  # blank: nothing to score, and nothing to review
    if m := re.search(r"(\d{4})[-/](\d\d)[-/](\d\d)", t):
        y, mo, d = map(int, m.groups())
    elif month := next((i + 1 for i, name in enumerate(MONTHS) if name in t), None):
        numbers = re.findall(r"\d+", t)
        if len(numbers) < 2:
            return None, False
        d, y, mo = int(numbers[0]), int(numbers[1]), month
    elif len(parts := re.findall(r"\d+", t.split()[0] if t.split() else "")) == 3:
        a, b, y = map(int, parts)
        if a > 12:
            d, mo = a, b
        elif b > 12:
            mo, d = a, b
        else:
            return None, True
    else:
        return None, False
    if y < 100:
        y += 2000 if y <= 30 else 1900
    try:
        return datetime.date(y, mo, d), True
    except ValueError:
        return None, False


def from_receipt(j: dict) -> dict:
    items = [{"description": i["item_name"], "amounts": [money(i["item_value"])]} for i in j["line_items"]]
    return dict(supplier=j["store_name"], date_text=j["date"], total=money(j["total"]), items=items,
                check=money(j["subtotal"]) or money(j["total"]))  # fmt: skip


def from_invoice(j: dict) -> dict:
    items = [
        {"description": i["item_desc"], "amounts": [money(i["item_net_worth"]), money(i["item_gross_worth"])]}
        for i in j["items"]
    ]
    # The seller field has the address after the name, and addresses start with a number.
    supplier = re.split(r"\d", j["header"]["seller"], maxsplit=1)[0].strip()
    return dict(supplier=supplier, date_text=j["header"]["invoice_date"], total=money(j["summary"]["total_gross_worth"]),
                items=items, check=money(j["summary"]["total_net_worth"]))  # fmt: skip


def answer(parsed_data: str) -> tuple[str, dict] | None:
    """(kind, answer), or None when the answer is incomplete or can't be read."""
    try:
        j = ast.literal_eval(json.loads(parsed_data)["json"])
        kind, a = ("invoice", from_invoice(j)) if "header" in j else ("receipt", from_receipt(j))
    except (ValueError, SyntaxError, KeyError, TypeError, AttributeError):
        return None
    date, readable = answer_date(a.pop("date_text"))
    a["date"] = date and date.isoformat()
    a["doubts"] = [] if readable else ["the date can't be read"]
    if date and date.year < 2000:
        return None  # Docket only stores dates from 2000 on
    # A line with no amount can't be scored, so it is left out rather than flagged.
    a["items"] = [i for i in a["items"] if i["description"] and None not in i["amounts"]]
    if not (a["supplier"] and a["total"] and a["items"]):
        return None
    if any(0 in i["amounts"] for i in a["items"]):
        a["doubts"].append("a line costs $0.00")
    lines = sum(i["amounts"][0] for i in a["items"])  # an invoice's net amounts, which aren't rounded per line
    if lines != a.pop("check"):
        a["doubts"].append(f"the lines add up to ${lines / 100:.2f}")
    return kind, a


# ---------- sample ----------


def download():
    for split in SPLITS:
        path = home() / "raw" / f"{split}.parquet"
        if not path.exists():
            print(f"Downloading {split}...")
            path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(DATASET.format(split=split), path.with_suffix(".part"))
            path.with_suffix(".part").rename(path)


def sample():
    import pyarrow.parquet as pq  # a dev dependency, only needed here

    download()
    pool = {"receipt": [], "invoice": []}
    seen = set()
    for split in SPLITS:
        batches = pq.ParquetFile(home() / "raw" / f"{split}.parquet").iter_batches(batch_size=100)
        rows = (row for batch in batches for row in batch.to_pylist())
        for n, row in enumerate(rows):  # ids repeat, so the row number names the entry
            found = answer(row["parsed_data"])
            photo = row["image"]["bytes"]
            if not found or not image_type(photo):
                continue
            kind, a = found
            # Some photos appear twice, and some receipts were photographed twice.
            same = (hashlib.sha256(photo).hexdigest(), (kind, squash(a["supplier"]), a["total"], a["date"]))
            if seen.intersection(same):
                continue
            seen.update(same)
            pool[kind].append(dict(key=f"{split}-{n}", kind=kind, answer=a, photo=photo))
    chosen = []
    for kind, count in (("receipt", RECEIPTS), ("invoice", INVOICES)):
        if len(pool[kind]) < count:
            sys.exit(f"Only {len(pool[kind])} {kind}s have complete answers.")
        picked = random.Random(SEED).sample(sorted(pool[kind], key=lambda e: e["key"]), count)
        for n, e in enumerate(picked):
            e["set"] = "practice" if n < round(count * PRACTICE_SHARE) else "test"
        chosen += picked
    (home() / "photos").mkdir(exist_ok=True)
    for e in chosen:
        photo = e.pop("photo")
        e["photo"] = f"{e['key']}.{image_type(photo)}"
        (home() / "photos" / e["photo"]).write_bytes(photo)
    (home() / "sample.json").write_text(json.dumps(chosen, indent=1), encoding="utf-8")
    write_review(chosen)
    print(f"Picked {len(chosen)} photos. Doubtful answers are in {home() / 'review.csv'}.")


def write_review(chosen):
    """Keep the decisions already made when the sample is picked again."""
    path = home() / "review.csv"
    decided = {r["key"]: r["decision"] for r in read_review()}
    with path.open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(["key", "kind", "set", "doubts", "decision"])
        for e in chosen:
            if e["answer"]["doubts"] or decided.get(e["key"]):  # rows added by hand stay
                out.writerow([e["key"], e["kind"], e["set"], "; ".join(e["answer"]["doubts"]), decided.get(e["key"], "")])


def read_review() -> list[dict]:
    path = home() / "review.csv"
    # utf-8-sig: Excel adds a byte-order mark when it saves
    return list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines())) if path.exists() else []


def entries(which: str) -> list[dict]:
    """The set's entries, leaving out those marked drop in review.csv and the lines of those marked nolines."""
    if which not in ("practice", "test"):
        sys.exit("The set is practice or test.")
    if not (home() / "sample.json").exists():
        sys.exit("Run `python -m docket.evaluate sample` first.")
    decisions = {r["key"]: r["decision"].strip().lower() for r in read_review()}
    chosen = json.loads((home() / "sample.json").read_text(encoding="utf-8"))
    for e in chosen:
        if decisions.get(e["key"]) == "nolines":
            e["answer"]["items"] = []
    return [e for e in chosen if e["set"] == which and decisions.get(e["key"]) != "drop"]


# ---------- run ----------


def readings_dir(prompt: str | None = None):
    """One folder per model and prompt, so a changed prompt gets fresh readings."""
    prompt = prompt or hashlib.sha256(ai.READ_PROMPT.encode()).hexdigest()[:8]
    return home() / "readings" / f"{re.sub(r'[^\w.-]', '_', os.environ.get('DOCKET_AI_MODEL', ''))}-{prompt}"


def run(which: str):
    if ai.demo_mode():
        sys.exit("Demo mode has no model to score. Add --env-file .env after `uv run`.")
    todo = [e for e in entries(which) if not (readings_dir() / f"{e['key']}.json").exists()]
    readings_dir().mkdir(parents=True, exist_ok=True)
    print(f"{len(todo)} to read, about {len(todo) * GAP_SECONDS // 60 + 1} minutes.")
    last = 0.0
    for n, e in enumerate(todo, 1):
        time.sleep(max(0.0, last + GAP_SECONDS - time.monotonic()))
        last = time.monotonic()
        photo = (home() / "photos" / e["photo"]).read_bytes()
        try:
            saved = read_with_one_retry(photo).model_dump(mode="json")
        except ai.AIError as error:
            # shortcut: matches the wording of ai.complete's messages, give AIError a kind if that wording changes
            if "limit" in str(error) or "reach" in str(error) or "key" in str(error):
                sys.exit(f"Stopped after {n - 1}: {error} The readings so far are kept.")
            if str(error) != ai.UNREADABLE:
                print(f"{e['key']}: {error} It will be tried again next run.")
                continue
            saved = {"error": str(error)}  # a failed reading scores zero
        (readings_dir() / f"{e['key']}.json").write_text(json.dumps(saved), encoding="utf-8")
        print(f"{n}/{len(todo)} {e['key']}")


def read_with_one_retry(photo: bytes) -> ai.Reading:
    """Docket can't tell the per-minute limit from the daily one, so wait once and try again."""
    try:
        return ai.read_invoice([(image_type(photo), photo)])
    except ai.AIError as error:
        if "limit" not in str(error):
            raise
        print(f"Limit reached, waiting {LIMIT_WAIT_SECONDS} seconds.")
        time.sleep(LIMIT_WAIT_SECONDS)
        return ai.read_invoice([(image_type(photo), photo)])


# ---------- score ----------


def same_name(got: str, want: str) -> bool:
    """Squashed names match when one holds the other, because the dataset's names often carry extra words."""
    return bool(got) and (got in want or want in got)


def score(a: dict, reading: dict) -> dict:
    """Compare one answer with one reading. date is None when the answer's date isn't scored."""
    r = reading if "error" not in reading else {}
    items = [(squash(i.get("description")), money(i.get("amount"))) for i in r.get("line_items", [])]
    found = 0
    for want in a["items"]:
        name = squash(want["description"])
        priced = [k for k in items if k[1] in want["amounts"]]
        # An exact name first, so a shorter name doesn't take another line's match.
        match = next((k for k in priced if k[0] == name), None) or next((k for k in priced if same_name(k[0], name)), None)
        if match:
            items.remove(match)
            found += 1
    return dict(
        supplier=same_name(squash(r.get("supplier")), squash(a["supplier"])),
        date=None if a["date"] is None else r.get("date") == a["date"],
        total=r.get("total") is not None and money(r["total"]) == a["total"],
        items_found=found,
        items=len(a["items"]),
    )


def pct(part, whole) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def rates(rows: list[dict]) -> dict:
    """Percent right for each field."""
    dated = [s["date"] for s in rows if s["date"] is not None]
    return dict(
        supplier=100 * sum(s["supplier"] for s in rows) / len(rows),
        date=100 * sum(dated) / len(dated),
        total=100 * sum(s["total"] for s in rows) / len(rows),
        lines=100 * sum(s["items_found"] for s in rows) / sum(s["items"] for s in rows),
    )


def report(results: list[tuple[str, dict]]) -> str:
    """results: (kind, score) pairs. One row per kind, then all of them."""
    lines = [f"{'':10}{'photos':>8}{'supplier':>10}{'date':>14}{'total':>8}{'lines':>8}"]
    for kind in ("receipt", "invoice", None):
        rows = [s for k, s in results if kind in (None, k)]
        if not rows:
            continue
        dated = [s["date"] for s in rows if s["date"] is not None]
        lines.append(
            f"{(kind + 's') if kind else 'all':10}{len(rows):>8}"
            f"{pct(sum(s['supplier'] for s in rows), len(rows)):>10}"
            f"{pct(sum(dated), len(dated)) + f' of {len(dated)}':>14}"
            f"{pct(sum(s['total'] for s in rows), len(rows)):>8}"
            f"{pct(sum(s['items_found'] for s in rows), sum(s['items'] for s in rows)):>8}"
        )
    return "\n".join(lines)


def scored(which: str, folder) -> list[tuple[dict, dict, dict]]:
    """(entry, reading, score) for each entry of the set that has a reading in folder."""
    out = []
    for e in entries(which):
        path = folder / f"{e['key']}.json"
        if path.exists():
            reading = json.loads(path.read_text(encoding="utf-8"))
            out.append((e, reading, score(e["answer"], reading)))
    return out


def show_score(which: str):
    found = scored(which, readings_dir())
    results, misses, unread = [(e["kind"], s) for e, _, s in found], [], len(entries(which)) - len(found)
    for e, reading, s in found:
        wrong = [f for f in ("supplier", "date", "total") if s[f] is False]
        if s["items_found"] < s["items"]:
            wrong.append(f"lines {s['items_found']}/{s['items']}")
        if wrong:
            misses.append(f"  {e['key']} ({e['kind']}): {', '.join(wrong)}" + (f" [{reading['error']}]" if "error" in reading else ""))
    print(f"Readings in {readings_dir()}")
    print(report(results))
    if unread:
        print(f"{unread} photos have no reading yet. Run `run {which}` to read them.")
    if misses:
        print("Misses:", *misses, sep="\n")


def chart():
    import matplotlib  # a dev dependency, only needed here

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    first, last = scored("test", readings_dir(FIRST_PROMPT)), scored("test", readings_dir())
    if len(first) != len(last) or len(last) != len(entries("test")):
        sys.exit("Read the test set with the first and the last prompt before drawing.")
    before, after = rates([s for *_, s in first]), rates([s for *_, s in last])
    receipts = rates([s for e, _, s in last if e["kind"] == "receipt"])
    invoices = rates([s for e, _, s in last if e["kind"] == "invoice"])
    blue, orange = "#257de0", "#f47230"

    def bars(name, title, groups, series):
        """series: (label, colour, values), one bar per group in each."""
        fig, ax = plt.subplots(figsize=(7, 3.6), dpi=150)
        width = 0.8 / len(series)
        for n, (label, colour, values) in enumerate(series):
            xs = [g + (n - (len(series) - 1) / 2) * width for g in range(len(groups))]
            drawn = ax.bar(xs, values, width * 0.92, color=colour, label=label)
            ax.bar_label(drawn, fmt="%.0f%%", padding=2, fontsize=8, color="#191919")
        ax.set_xticks(range(len(groups)), groups)
        ax.set_ylim(0, 110)
        ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
        ax.set_title(title, loc="left", fontsize=11, color="#191919")
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(colors="#666666")
        ax.grid(axis="y", color="#e5e5e5", linewidth=0.8)
        ax.set_axisbelow(True)
        if len(series) > 1:
            ax.legend(frameon=False, loc="lower right", bbox_to_anchor=(1, 1), ncol=2, fontsize=8)
        fig.tight_layout()
        path = Path(__file__).parent.parent / "docs" / name
        fig.savefig(path)
        plt.close(fig)
        print(f"Wrote {path}")

    average = lambda r: sum(r.values()) / len(r)
    n = len(last)
    bars("accuracy-before-after.png", f"Average accuracy on {n} test photos",
         ["first prompt", "last prompt"], [("", blue, [average(before), average(after)])])  # fmt: skip
    bars("accuracy-by-field.png", f"Accuracy by field on {n} test photos", list(before),
         [("first prompt", blue, list(before.values())), ("last prompt", orange, list(after.values()))])  # fmt: skip
    bars("receipts-vs-invoices.png", "Receipt photos against clean invoices, last prompt", list(receipts),
         [("receipts", blue, list(receipts.values())), ("invoices", orange, list(invoices.values()))])  # fmt: skip


def main():
    command, *rest = sys.argv[1:] or [""]
    if command == "sample" and not rest:
        sample()
    elif command == "run" and len(rest) == 1:
        run(rest[0])
    elif command == "score" and len(rest) == 1:
        show_score(rest[0])
    elif command == "chart" and not rest:
        chart()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
