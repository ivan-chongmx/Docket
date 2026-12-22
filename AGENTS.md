# Docket

A web app that turns photos of supplier invoices into a sheet, analytics and answers. The spec is GitHub issue #1.

## Run

- App: `uv run uvicorn docket.app:app --host 0.0.0.0`, then http://localhost:8000
- Made-up data: `uv run python -m docket.demo load`. `reset` erases everything first.
- Tests: `uv run pytest`
- Real AI: put `DOCKET_AI_KEY`, `DOCKET_AI_MODEL` and `DOCKET_AI_URL` in `.env`, which git ignores, and add `--env-file .env` after `uv run`. Never open `.env`.
- `DOCKET_DATA` moves the database and photos. The default is `data/`, which git ignores.

## Key decisions

- List or total invoices through the `invoices` and `line_items` views, never the `stored_` tables. Only saving, deleting and the demo reset touch those. The `invoices` view is the one place that leaves out deleted invoices.
- Money is whole cents in the database. A reading and the question views use dollars.
- Every model call goes through `ai.complete`. Tests replace only that.
- The model writes SQL for a question. `db.run_query` runs it read-only, one statement, with time and row limits.
- "Add anyway" sends the reading back from the page, so the server keeps nothing for a duplicate.
- The page has no framework or build step. Invoice text goes in through `.value`, `.textContent` or `esc()`.

## Known problems

- The tested model is Gemini's `gemini-3.5-flash-lite`, which allows 500 requests a day. `gemini-helium` allows only 20. On 2026-12-22 Flash-Lite read phone photos of the 3 invoices in `docs/printable-invoices.html` with the right totals, and answered the 4 example questions correctly. Only those 3 invoices are tested.
- Gemini's free tier lets Google use and review what is sent. Use only made-up or redacted invoices with it.
- Photos are sent to the AI at full size. Some services refuse large requests.
- Every open page asks for the whole sheet every 3 seconds.
- `prototype/` is throwaway.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `ivan-chongmx/Docket`. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and one `docs/adr/` at the repo root. See `docs/agents/domain.md`.
