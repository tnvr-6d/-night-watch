# Night Watch

Real-time fraud rule engine for BYTE CITY AI Hackathon, Mission 01 (RUET CSE Fest 2K27).

| Endpoint | Purpose |
|---|---|
| `GET /health` | `{"status":"ok"}` |
| `POST /decide` | one event in, one decision out |

## Run

```
pip install -r requirements.txt
uvicorn app.main:app --port 8000 --workers 1
python scripts/replay.py http://localhost:8000 tests/Night_Watch_Night_0.json
```

Tests: `pip install pytest && python -m pytest -q tests`

## Deploy

The `Dockerfile` runs on any container host and listens on `$PORT`. Keep **one instance and one worker**: the state of each night is in memory.

## How it works

- `app/validate.py`: request checks and error codes.
- `app/engine.py`: one `Night` per `session_id`. Events wait for their `seq`. A gap is given up `gap_timeout_ms` after the first later event arrived. Duplicates get the stored answer. Processing an event never yields to another request, so a rush cannot overspend an account.
- `app/compiler.py`: turns a rule's English into an exact condition. It cuts out the outcome, normalises comparisons and lists, links each clause to one keyword, then parses the and/or/not grouping by lowest cost. No network call, a few milliseconds per rule.
- `app/features.py`: the keyword table, computed from the night's full history, so a new rule sees everything that already happened.
- `app/rules.py`: strict-type operators, priority, stop, defaults.
- `app/llm.py`: optional. If `LLM_API_KEY` is set, only rule texts the parser is unsure about are sent to the model, with a 6 s limit. With `LLM_MODE=all` the model reads every rule, and the parser wins only where it is sure and the model finds no keyword. If the call fails, the parser's best reading is used. Defaults to OpenAI `gpt-6.1-terra`; change with `LLM_MODEL`, `LLM_EFFORT`, or `LLM_BASE_URL` (any OpenAI-compatible API). Check it with `python scripts/check_llm.py`.

## Organizers' clarifications applied

- Several matched rules: the strictest decision wins (DECLINE, then HOLD, then APPROVE).
- `reason_codes` come only from matched rules with the winning decision, without `NONE` when there is another reason.
- A duplicate may have a different `received_at`.

## Tech stack and AI disclosure

Python 3.13, uvicorn (plain ASGI, no framework), pytest.

AI coding assistant: Claude (Anthropic) wrote the code, tests and this README from the problem statement. No AI model runs in the service unless `LLM_API_KEY` is set; then an OpenAI model reads the rule texts the parser is unsure about (or all of them with `LLM_MODE=all`).
