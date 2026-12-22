# Docket

Docket is a web app for small shop owners. You photograph a paper supplier invoice on your phone, and its line items are added to a sheet. You can then see where the money goes each month and ask questions in plain English.

![The sheet, analytics and answers on a phone, with made-up invoices](docs/screenshot.png)

It runs without an AI key in demo mode. In that mode photos aren't read. Each one adds the same made-up invoice, and only the suggested questions get answers.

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

Anyone on the same wifi can open the app while it runs. For the laptop only, leave out `--host 0.0.0.0`.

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

## Test it

```
uv run pytest
```
