"""Builds the online demo from the app's own files.  python online/build.py [folder]"""

import json
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

HERE = Path(__file__).parent
REPO = HERE.parent
# Python packages that Pyodide lacks or has too old. Docket's locked versions are used.
WHEELS = ["fastapi", "starlette", "python-multipart", "opentelemetry-api", "annotated-doc"]


def build(site: Path):
    shutil.rmtree(site, ignore_errors=True)
    site.mkdir(parents=True)
    locked = {p["name"]: p["version"] for p in tomllib.loads((REPO / "uv.lock").read_text("utf-8"))["package"]}
    with zipfile.ZipFile(site / "docket.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for file in sorted((REPO / "docket").glob("*.py")):
            if file.name != "evaluate.py":
                z.write(file, f"docket/{file.name}")
        z.write(HERE / "start.py", "start.py")
        z.writestr("wheels.json", json.dumps([f"{name}=={locked[name]}" for name in WHEELS]))
    page = (REPO / "docket/page.html").read_text("utf-8")
    boot = (HERE / "boot.js").read_text("utf-8")
    assert page.count("\n<script>\n") == 1, "boot.js goes before the page's one script"
    page = page.replace("\n<script>\n", f"\n<script>\n{boot}</script>\n<script>\n")
    (site / "index.html").write_text(page, "utf-8")


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "site/Docket"  # the path it has on GitHub Pages
    # The folder is erased first, so refuse one that holds anything but an earlier build.
    if folder.exists() and {f.name for f in folder.iterdir()} - {"index.html", "docket.zip"}:
        sys.exit(f"{folder} holds other files, so nothing was built.")
    build(folder)
    print(f"Built {folder}")
