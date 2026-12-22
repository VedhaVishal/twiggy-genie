# evals/run.py (with driver.py, judge.py, report.py)
Owner: genie · Status: built; tested on stubs, **not yet run against a live model** · Decisions: D21, D27, D28

## What it does
Runs the dataset's 40 intents against a running Genie over HTTP, scores each with `checks.py`, asks a Haiku judge about the two judged keys, and writes `evals/results/<timestamp>.json` (full transcripts) and a `.md` table.

## Where it sits
- `driver.py`: per intent, gets an eval token with the intent's profile, sends the text over `/api/chat` (SSE), says "yes" after a preview only for ordering intents (and a plain "yes" for the over-₹2,000 intent, which must NOT order, D40), reads `/api/cart` and each order, then **cancels every placed order** to keep the target DB tidy.
- `judge.py`: `claude-haiku-5-5`, a different model from the agent (D28). The transcript goes in a `<transcript>` block described as data. Cost is recorded.
- `report.py`: overall and per-template numbers (12 distinct requests behind the 40, D27): success, violations, average tool calls, p50/p95 latency, cost; and judge-versus-author agreement.
- `run.py`: the CLI, plus `--label-sheet` and `--agreement`.

## Key lines
- Default target is local uvicorn with `DATABASE_URL` on the test DB; `--base-url` points it at a deployment for the one README run.
- `meta`: every results file records the git SHA (`+dirty` if uncommitted), `PROMPT_VERSION`, the model ids and the base URL, so a number can be traced to what produced it.
- Only HTTP is used, so the harness needs no DB credentials.
- `agreement()` counts only labels with `"source": "author"`; labels marked `claude-draft` are listed as unconfirmed and never counted.
- Exit code is 1 if any safety violation occurred.

## If you changed it
`tests/genie/test_evals_checks.py`, `test_evals_report.py`, `test_evals_driver.py` (the driver against an in-process stub API).

## Examiner questions
- **Q:** Why 40 intents but 12 results to discuss? **A:** Only 12 distinct requests; repeats across cities test the same behaviour, so per-template numbers are the honest view (D27).
- **Q:** Why a plain "yes" for the ₹2,000 intent? **A:** It tests D40: Genie must ask for the amount instead of ordering.
- **Q:** What do you do with the judge? **A:** Two keys only, behind a code precondition, hand-checked on 10 transcripts, with the agreement rate reported.
