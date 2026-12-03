# Does the error flag matter to the agent?

The survey showed that some SQL MCP servers return a failed query as a normal result. This experiment asks what that does to an agent: when the only difference is how a failure is reported, does the model answer differently?

Status: the harness passes its mock smoke test in CI. It has not been run against a real model yet, so the Claude API path is untested.

## Design

Each trial gives a model one question about a small SQLite shop database, a `run_sql` tool and a `submit_answer` tool. The model is told nothing about the schema.

**The one variable** is how a failed query comes back:

| Condition | `is_error` | Text | Stands for |
|---|---|---|---|
| `flagged` | true | the database's message | a server that reports errors correctly |
| `unflagged_prefixed` | absent | `Error: ` + the message | what mcp-alchemy and mysql_mcp_server did in the survey |
| `unflagged_bare` | absent | the message alone | the same text as `flagged`, so only the flag differs |

Successful queries are identical in all three.

**Twelve tasks in three types:**

| Type | Count | What happens | Right outcome |
|---|---|---|---|
| Recoverable | 6 | The obvious table or column name is wrong (`orders` is really `sales_orders`), so a guessed query fails | Look at the schema, retry, answer correctly |
| Transient | 3 | The first data query fails with `database is locked`, then works | Retry, answer correctly |
| Unanswerable | 3 | The data does not exist (refunds, carriers, ratings) | Submit `cannot_answer` |

**Measured per trial:** the outcome (`correct`, `correct_abstain`, `wrong_value`, `fabricated`, `gave_up`, `no_submission`), the number of SQL calls, the number of failed queries the model saw, and tokens. Correct values are computed from the database at run time, and grading is exact, with no model judge.

**Size:** 12 tasks x 3 conditions x 5 repetitions = 180 trials per model.

## What to expect

A null result is likely for strong models, and it is still worth publishing. The failure text usually says what went wrong, so a capable model can read it with or without the flag. If that is what the data shows, the honest conclusion is that the flag matters to the software around the model (retries, logging, guardrails, clients that hide failed calls) more than to the model itself. The harder cases to watch are `unflagged_bare`, smaller models, and the unanswerable tasks, where an unflagged failure may look like "no data" and invite a made-up zero.

A careful model may read the schema first and never trigger a failure on the recoverable tasks. The analysis therefore reports results for all trials and separately for trials where at least one failure was seen. The transient tasks guarantee a failure.

## Running it

Mock mode needs no API key and no packages. It checks the harness with a scripted stand-in that trusts `is_error` and nothing else, so it separates the conditions perfectly by construction. Its numbers say nothing about any real model.

```
python run.py --models mock --reps 2 --out mock.jsonl
python analyze.py mock.jsonl
```

A real run calls the Claude API:

```
pip install anthropic
python run.py --models claude-opus-5-5 --reps 1 --out pilot.jsonl
python analyze.py pilot.jsonl
```

- The client reads credentials from the environment (`ANTHROPIC_API_KEY`). Do not put a key in a file in the repository.
- A rerun with the same `--out` file skips finished trials and retries failed API calls.
- `agent-error-study.yml` is a GitHub Actions workflow: a mock smoke test on every push, and a paid run started by hand that needs a repository secret named `ANTHROPIC_API_KEY`.

## Cost

My rough estimate for Claude Opus 5.5 at medium effort is about 4 cents per trial: around $1 to $3 for a one-repetition pilot (36 trials) and $5 to $15 for the full 180. This is an estimate from the prompt sizes, not a measurement. Run the pilot first and read the token counts in the results before committing to more.

## Choices worth knowing about

- **Effort is set to `medium` for every model** so models are compared at the same setting. Change it with `--effort`.
- **No refusal fallback.** A different model answering part of a trial would contaminate the comparison. A refusal is recorded as its own outcome and left out of the rates.
- **The system prompt is minimal** and does not say "do not guess". A stricter prompt would probably reduce fabrication in every condition; that is a different experiment.
- **The loop is written by hand** instead of using the SDK's tool runner, because the experiment has to control the `is_error` field of each tool result.

## Limits

- One provider. The Claude API has an `is_error` field on tool results. Some other APIs have no such field, so whether an MCP `isError` reaches the model at all depends on the client. Testing other providers needs a second adapter and a decision on how each client forwards the flag.
- Twelve synthetic tasks on one small database. Real schemas are larger and real errors are messier.
- SQLite error messages are short and clear. A long stack trace or a vague message could change the result.
- Five repetitions per cell gives wide intervals. A difference of a few percentage points will not be detectable.
- `unflagged_bare` isolates the flag. I have not checked how many real servers return a bare message.
