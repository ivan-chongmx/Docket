"""Builds the online demo and runs its Python part here. The browser part is checked by hand, see AGENTS.md."""

import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).parent.parent

CALLS = """
import asyncio, json, sys
import httpx2
sys.modules["httpx"] = httpx2  # Pyodide has the older name of the same library
class Body:  # stands in for the bytes JavaScript sends
    def to_bytes(self): return b""
exec(open("start.py").read())
async def main():
    async def get(path):
        status, _, content = await handle("GET", path, "", Body())
        return status, content.decode("utf-8-sig")
    return [await get("/api/invoices"), await get("/api/sheet.csv"), json.loads(sample())]
print(json.dumps(asyncio.run(main())))
"""


def test_online_demo_files_answer_the_web_api_without_a_key(tmp_path):
    subprocess.run([sys.executable, REPO / "online/build.py", tmp_path / "site"], check=True)
    assert sorted(f.name for f in (tmp_path / "site").iterdir()) == ["docket.zip", "index.html"]
    page = (tmp_path / "site/index.html").read_text("utf-8")
    assert re.search(r"pyodide/v\$\{VERSION\}", page) and re.search(r"VERSION = '\d+\.\d+\.\d+'", page)

    app = tmp_path / "app"
    with zipfile.ZipFile(tmp_path / "site/docket.zip") as z:
        assert all(re.fullmatch(r"docket/\w+\.py|start\.py|wheels\.json", n) for n in z.namelist())
        z.extractall(app)
    assert all(re.fullmatch(r"[\w-]+==[\d.]+", w) for w in json.loads((app / "wheels.json").read_text()))

    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "PYTHONPATH"))}
    env["DOCKET_DATA"] = str(tmp_path / "data")
    ran = subprocess.run([sys.executable, "-c", CALLS], cwd=app, env=env, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    (status, sheet), (csv_status, csv), sample = json.loads(ran.stdout)
    assert (status, csv_status) == (200, 200)
    assert json.loads(sheet)["demo"] is True and len(json.loads(sheet)["invoices"]) == 32
    assert csv.startswith("Date,Supplier,")
    assert (sample["number"], sample["total"], len(sample["line_items"])) == ("ND-4422", "302.75", 3)
