# Docket

[![Tests](https://github.com/ivan-chongmx/Docket/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ivan-chongmx/Docket/actions/workflows/tests.yml?query=branch%3Amain)

**[Try the online demo](https://ivan-chongmx.github.io/Docket/)**. It runs in your browser with made-up invoices and no AI. The first load can take up to a minute.

Docket is a web app for small shop owners. You photograph a paper supplier invoice on your phone, and its line items are added to a sheet. You can then see where the money goes each month and ask questions in plain English.

![The sheet, analytics and answers on a phone, with made-up invoices](docs/screenshot.png)

It runs without an AI key in demo mode. In that mode photos aren't read. Each one adds the same made-up invoice, and only the suggested questions get answers.

Docket uses an existing AI model and scores how well it reads invoices. It trains no model. The work is in the prompt and the evaluation.

## Demo video

https://github.com/user-attachments/assets/e6f0ecfa-4c26-4b92-b62b-d2f888e8b7aa



## Run it

You need [uv](https://docs.astral.sh/uv/).

```
uv run python -m docket.demo load
uv run uvicorn docket.app:app --host 0.0.0.0
```

Open http://localhost:8000 on the laptop.

To open it on a phone:

1. Connect the phone to the same wifi as the laptop.
2. Run `ipconfig` on the laptop and find the IPv4 address, such as 192.168.1.20.
3. Open `http://192.168.1.20:8000` on the phone, with your own address. If Windows asks, allow Python on private networks.

Anyone on the same wifi can open the app while it runs. See Limits.

## Use a real AI

Docket talks to any AI service with an OpenAI-compatible API. It was tested with Google's Gemini `gemini-3.5-flash-lite`, which has a free tier of 500 requests a day.

Get a key in Google AI Studio. Then create a file named `.env` in the repo folder. Git ignores it.

```
DOCKET_AI_KEY=your-key
DOCKET_AI_MODEL=gemini-3.5-flash-lite
DOCKET_AI_URL=https://generativelanguage.googleapis.com/v1beta/openai/
```

Then add `--env-file .env` after `uv run`:

```
uv run --env-file .env uvicorn docket.app:app --host 0.0.0.0
```

A free AI service may use what it receives to train its models. Gemini's free tier lets Google use and review what you send. Send it only made-up or redacted invoices.

## Start the demo again

```
uv run python -m docket.demo reset
```

This erases every invoice and photo, including real ones, and loads the made-up data again. It asks first.

## Score the model

Docket can score its readings against 150 photos with known answers from a public dataset: 100 receipt photos and 50 computer-made invoices. 50 are for practice and 100 for the final test.

```
uv run python -m docket.evaluate sample
uv run --env-file .env python -m docket.evaluate run practice
uv run --env-file .env python -m docket.evaluate score practice
```

`sample` downloads 280 MB into `data/eval/` and lists doubtful answers in `data/eval/review.csv`. Write `drop` in the decision column to leave one out, or `nolines` to score it without its line items. `score` prints the percentage correct for supplier, date, total and line items, split into receipts and invoices.

`chart` draws the test scores of the first and last prompts into `docs/`.

## Results

Issue #13 improved the reading prompt in 1 round on the 46 practice photos. It added 4 rules. A date whose second number is over 12 is month first. Each printed row is one item. A description is the item's name only. Discounts are negative line items. The final test read the 100 test photos once with each prompt. Neither prompt was tuned on them.

![Average accuracy rose from 81% to 90%](docs/accuracy-before-after.png)

![Accuracy by field](docs/accuracy-by-field.png)

| field | first prompt | last prompt |
|---|---|---|
| supplier | 92% | 96% |
| date, 61 photos | 64% | 93% |
| total | 96% | 97% |
| line items | 73% | 72% |

The date gained most. The first prompt read every date day first, so it left American invoice dates like 08/21/2019 blank. Line items fell 1 point. 12 photos changed, 5 up and 7 down, mostly from single misread letters and from answers that split one item's notes into separate items. Dates are scored only when day and month can't be swapped.

A line item counts as right when its amount matches and one name contains the other. The first rule needed the exact name. It was loosened after the practice scores and before any test photo was read, because it failed lines with the right amount and extra words in the name. Both prompts are scored with the same rule. With the exact-name rule, line items go from 68% to 64% on the test photos, and the average of the 4 fields goes from 80% to 88%.

![Receipt photos against clean invoices](docs/receipts-vs-invoices.png)

Receipt photos and computer-made invoices score about the same on supplier, date and total. Line items differ: 60% on receipts and 96% on invoices. Many receipt misses are errors in the dataset's answers, such as an address given as the item name.

## Limits

- The evaluation's photos are till receipts and computer-made invoices from a public dataset, not real supplier invoices. On real phone photos, only the 3 invoices in `docs/printable-invoices.html` were tested.
- Anyone on the same wifi can open the app while it runs. It has no login. For the laptop only, leave out `--host 0.0.0.0`.
- Photos go to the AI at full size. Some services refuse large requests.

## Test it

```
uv run pytest
```

## Licence

The code is under the [MIT licence](LICENSE). It doesn't cover the evaluation dataset, which isn't in this repo.
