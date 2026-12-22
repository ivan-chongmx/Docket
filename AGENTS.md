# Docket

A web app that turns photos of supplier invoices into a sheet, analytics and answers. The spec is GitHub issue #1.

## Run

- App: `uv run uvicorn docket.app:app --host 0.0.0.0`, then http://localhost:8000
- Made-up data: `uv run python -m docket.demo load`. `reset` erases everything first.
- Tests: `uv run pytest`. `.github/workflows/tests.yml` runs them on GitHub for every pull request and push to main. After a push to main passes, its `publish-demo` job builds the online demo and publishes it at https://ivan-chongmx.github.io/Docket/.
- Real AI: put `DOCKET_AI_KEY`, `DOCKET_AI_MODEL` and `DOCKET_AI_URL` in `.env`, which git ignores, and add `--env-file .env` after `uv run`. Never open `.env`.
- Scoring, issue #12: `uv run python -m docket.evaluate sample`, then `run practice` and `score practice` with `--env-file .env`. Use `test` only for the final score. `chart` draws the test scores of the first and last prompts into `docs/`.
- Online demo: `uv run python online/build.py` writes `online/site/Docket/`, which git ignores. View it with `uv run python -m http.server 8001 --directory online/site`, then http://localhost:8001/Docket/. The subpath matches GitHub Pages. Build again after a change.
- `DOCKET_DATA` moves the database and photos. The default is `data/`, which git ignores.

## Key decisions

- List or total invoices through the `invoices` and `line_items` views, never the `stored_` tables. Only saving, deleting and the demo reset touch those. The `invoices` view is the one place that leaves out deleted invoices.
- Deleting a line item is permanent. Its id is never used again, so an old page can't change a newer line item. `PRAGMA user_version` holds the highest deleted id. Save line items through `db.add_line_item`.
- The owner can't clear a line item's amount. Docket works it out again from the quantity and unit price, or refuses if either is missing. A new line item, or one the AI read without an amount, still starts blank.
- Saving an edit returns `was`, the invoice or line item before it. The page keeps the last one for a single step of Undo, which saves the old value back. After a quantity or unit price it also saves the old amount back.
- Money is whole cents in the database. A reading and the question views use dollars.
- Every model call goes through `ai.complete`. Tests replace only that.
- The model writes SQL for a question. `db.run_query` runs it read-only, one statement, with time and row limits.
- "Add anyway" sends the reading back from the page, so the server keeps nothing for a duplicate.
- The evaluation uses `mychen76/invoices-and-receipts_ocr_v1`, which states no licence. Its photos and answers stay in `data/eval/`, never in the repo.
- Readings are saved in a folder named after the model and a hash of `READ_PROMPT`, so a changed prompt is read afresh and an unchanged one costs no requests.
- `run` starts a reading every 5 seconds, because the free tier allows 15 a minute. At a limit it waits 60 seconds and tries once more, then stops. Docket can't tell the per-minute limit from the daily one.
- Dates are scored only when day and month can't be swapped. Most of the dataset is American, and Docket's prompt reads dates day first.
- An invoice's seller is cut at the first digit to drop the address. Either its net or gross line amount counts as right.
- A supplier or a line's description counts as right when one name contains the other once spaces and punctuation are gone, because the dataset's names often carry extra words, like "Walmart Walmart". A line tries an exact name first.
- `FIRST_PROMPT` in `evaluate.py` is the hash of the prompt before issue #13. `chart` compares its test readings with the current prompt's.
- Issue #13 stopped after 1 prompt round. Most line misses left were errors in the dataset's answers, such as an address given as the item name.
- The prompt reads discounts and coupons as negative line items. GST stays a field, not a line.
- In `review.csv`, `drop` leaves a photo out and `nolines` scores it without its line items, for answers whose lines are wrong but whose total is right.
- The online demo runs Docket's Python code in the visitor's tab with Pyodide. `online/boot.js` sends every `/api/` request there. `online/start.py` replaces the one call that starts threads, because a tab can't start any.
- The code is under the MIT licence, which doesn't cover the evaluation dataset. The demo link is in the README and the repo's website field.
- `page.html` serves both versions. `boot.js` sets `window.onlineDemo`, which adds the sample photo button and gives photo links blob addresses. The laptop version has no `onlineDemo`.
- The sample photo is drawn in the tab from `ai.read_invoice`'s demo reply, so the two always match, including today's date. One tap adds it.
- `boot.js` fixes the Pyodide version. The FastAPI packages come from PyPI at the versions in `uv.lock`, without checking what they depend on. Pydantic and openai are Pyodide's older versions. After changing `uv.lock` or the Pyodide version, open the demo and use every tab.
- The demo's notice links to the README's `#results` section. Change `boot.js` if that heading changes.
- The page has no framework or build step. Invoice text goes in through `.value`, `.textContent` or `esc()`.
- The owner can close the New invoice dialog while Docket reads. The photos stay in the page until the invoice is added or they are discarded, and the header button says "Reading" or "Finish invoice".
- In `page.html`, the tabs and the messages come before `<main>`, so the keyboard reaches them without passing every box in the sheet. `fill()` names each control after its invoice or line item. When a button removes itself, `land()` moves the keyboard focus somewhere useful.

## Known problems

- The tested model is Gemini's `gemini-3.5-flash-lite`, which allows 500 requests a day. `gemini-helium` allows only 20. On 2026-12-22 Flash-Lite read phone photos of the 3 invoices in `docs/printable-invoices.html` with the right totals, and answered the 4 example questions correctly. Only those 3 invoices are tested.
- Gemini's free tier lets Google use and review what is sent. Use only made-up or redacted invoices with it.
- Photos are sent to the AI at full size. Some services refuse large requests.
- Every open page asks for the whole sheet every 3 seconds.
- The online demo needs both jsdelivr and PyPI to be up. The page freezes for a few seconds while it loads, longer on a slow phone.
- Undo can't blank an amount. If an edit made Docket work out a blank amount, Undo puts the quantity or price back but leaves the amount.
- A message about a refused value disappears after 6 seconds, and Windows high contrast hides the chart bars.
- `prototype/` is throwaway. `page.html` now has the design in `round-3.html`.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `ivan-chongmx/Docket`. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and one `docs/adr/` at the repo root. See `docs/agents/domain.md`.
