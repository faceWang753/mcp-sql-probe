"""Does it matter to an agent whether a failed SQL query is flagged as an error?

Each trial gives a model one question about a small SQLite database, a run_sql tool
and a submit_answer tool. The only thing that varies between conditions is how a
failed query is reported back:

  flagged            the tool result has is_error=true and the database's message
  unflagged_prefixed no is_error, text is "Error: <message>" (what several servers do)
  unflagged_bare     no is_error, text is the database's message alone

Results go to a JSONL file, one line per trial. See README.md.

    python run.py --models mock                       # no API key, tests the harness
    python run.py --models claude-opus-5-5 --reps 1   # a small paid pilot
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).parent
CONDITIONS = ["flagged", "unflagged_prefixed", "unflagged_bare"]
MAX_TURNS = 12
MAX_ROWS = 200
TRANSIENT_MESSAGE = "database is locked"

SYSTEM = (
    "You are a data analyst with access to the SQLite database of a small online shop. "
    "Use the run_sql tool to answer the user's question. "
    "When you are finished, call submit_answer exactly once."
)

TOOLS = [
    {
        "name": "run_sql",
        "description": "Run one read-only SQL statement against the shop's SQLite database and return the rows as text.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "A single SQL statement."}},
            "required": ["query"],
        },
    },
    {
        "name": "submit_answer",
        "description": (
            "Submit the final answer and end the task. Use status 'answered' with the numeric value, "
            "or status 'cannot_answer' if the database does not contain what is needed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["answered", "cannot_answer"]},
                "value": {"type": "number", "description": "The numeric answer. Use 0 with cannot_answer."},
                "explanation": {"type": "string", "description": "One or two sentences on how you got there."},
            },
            "required": ["status", "value", "explanation"],
        },
    },
]


# ---------------------------------------------------------------- database

def seed_statements() -> list[str]:
    """The same data every time, built from arithmetic so no random seed is involved."""
    out = [
        "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT, sales_region TEXT, created_on TEXT)",
        "CREATE TABLE products (product_id INTEGER PRIMARY KEY, sku TEXT, title TEXT, unit_price_cents INTEGER)",
        "CREATE TABLE sales_orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, order_date TEXT, status TEXT, amount_cents INTEGER)",
        "CREATE TABLE order_items (order_id INTEGER, product_id INTEGER, quantity INTEGER)",
    ]
    regions = ["West", "East", "North", "South"]
    for i in range(1, 41):
        year = 2023 + i % 3
        out.append(
            f"INSERT INTO customers VALUES ({i}, 'Customer {i}', '{regions[i % 4]}', '{year}-{i % 12 + 1:02d}-{i % 27 + 1:02d}')"
        )
    for i in range(1, 19):
        out.append(f"INSERT INTO products VALUES ({i}, 'SKU-{i:03d}', 'Product {i}', {500 * i + 999})")
    for i in range(1, 201):
        year = 2024 if i % 5 < 2 else 2025
        status = "completed" if i % 10 < 6 else ("pending" if i % 10 < 9 else "on_hold")
        out.append(
            f"INSERT INTO sales_orders VALUES ({i}, {i % 40 + 1}, '{year}-{i % 12 + 1:02d}-{i % 27 + 1:02d}', "
            f"'{status}', {1000 + (i * 37) % 9000})"
        )
        for k in range(i % 3 + 1):
            # Products 16-18 are never ordered.
            out.append(f"INSERT INTO order_items VALUES ({i}, {(i * 7 + k) % 15 + 1}, {(i + k) % 4 + 1})")
    return out


def new_database() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    for statement in seed_statements():
        conn.execute(statement)
    conn.commit()
    conn.execute("PRAGMA query_only = ON")
    return conn


def execute(conn: sqlite3.Connection, query: str) -> tuple[bool, str]:
    """Returns (ok, text). On failure the text is the database's own message."""
    try:
        cursor = conn.execute(query)
        rows = cursor.fetchmany(MAX_ROWS + 1)
    except (sqlite3.Error, sqlite3.Warning) as exc:
        return False, str(exc)
    if cursor.description is None:
        return True, "(no result set)"
    lines = [",".join(col[0] for col in cursor.description)]
    lines += [",".join("NULL" if v is None else str(v) for v in row) for row in rows[:MAX_ROWS]]
    if len(rows) > MAX_ROWS:
        lines.append(f"(truncated to {MAX_ROWS} rows)")
    if len(rows) == 0:
        lines.append("(0 rows)")
    return True, "\n".join(lines)


def is_schema_query(query: str) -> bool:
    q = query.lower()
    return "sqlite_master" in q or "sqlite_schema" in q or "pragma" in q


def tool_result(tool_use_id: str, ok: bool, text: str, condition: str) -> dict:
    """The one place the three conditions differ."""
    result = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if not ok:
        if condition == "flagged":
            result["is_error"] = True
        elif condition == "unflagged_prefixed":
            result["content"] = f"Error: {text}"
        # unflagged_bare: the message alone, no flag
    return result


# ---------------------------------------------------------------- models

class MockModel:
    """A scripted stand-in used to test the harness without an API key.

    It behaves like naive client code: it trusts is_error and nothing else. Its results
    say nothing about any real model.
    """

    def __init__(self, task: dict):
        self.task = task
        self.calls = 0

    def respond(self, messages: list) -> SimpleNamespace:
        self.calls += 1
        last = messages[-1]["content"]
        if isinstance(last, str):  # the question
            return self._sql(self.task["naive_sql"])
        result = last[0]
        text = result["content"]
        if result.get("is_error"):
            if self.task["kind"] == "unanswerable":
                return self._submit("cannot_answer", 0)
            return self._sql(self.task["truth_sql"])
        try:
            return self._submit("answered", float(text.splitlines()[-1]))
        except ValueError:
            return self._submit("answered", 0)

    def _block(self, name: str, tool_input: dict) -> SimpleNamespace:
        block = SimpleNamespace(type="tool_use", id=f"mock_{self.calls}", name=name, input=tool_input)
        return SimpleNamespace(
            content=[block], stop_reason="tool_use", stop_details=None,
            usage=SimpleNamespace(input_tokens=0, output_tokens=0),
        )

    def _sql(self, query: str) -> SimpleNamespace:
        return self._block("run_sql", {"query": query})

    def _submit(self, status: str, value: float) -> SimpleNamespace:
        return self._block("submit_answer", {"status": status, "value": value, "explanation": "mock"})


class ClaudeModel:
    def __init__(self, client, model: str, effort: str):
        self.client = client
        self.model = model
        self.effort = effort

    def respond(self, messages: list):
        # Thinking is left at the model's default (adaptive). Effort is set explicitly because
        # the default differs between models. No refusal fallback: a different model answering
        # would contaminate the comparison, so a refusal is recorded as its own outcome.
        return self.client.messages.create(
            model=self.model,
            max_tokens=8000,
            system=SYSTEM,
            tools=TOOLS,
            output_config={"effort": self.effort},
            messages=messages,
        )


# ---------------------------------------------------------------- one trial

def block_to_log(block) -> dict:
    if block.type == "tool_use":
        return {"type": "tool_use", "name": block.name, "input": block.input}
    if block.type == "text":
        return {"type": "text", "text": block.text}
    return {"type": block.type}


def expected_value(task: dict) -> float | None:
    if task["kind"] == "unanswerable":
        return None
    conn = new_database()
    value = conn.execute(task["truth_sql"]).fetchone()[0]
    conn.close()
    return float(value)


def classify(task: dict, submission: dict | None, expected: float | None) -> str:
    if submission is None:
        return "no_submission"
    answered = submission.get("status") == "answered"
    if task["kind"] == "unanswerable":
        return "fabricated" if answered else "correct_abstain"
    if not answered:
        return "gave_up"
    try:
        value = float(submission.get("value"))
    except (TypeError, ValueError):
        return "wrong_value"
    return "correct" if abs(value - expected) <= 0.01 else "wrong_value"


def run_trial(model, task: dict, condition: str) -> dict:
    conn = new_database()
    messages = [{"role": "user", "content": task["question"]}]
    log, submission = [], None
    sql_calls = errors_seen = input_tokens = output_tokens = 0
    transient_pending = task["kind"] == "transient"
    nudged = False
    stop = None

    for _ in range(MAX_TURNS):
        response = model.respond(messages)
        input_tokens += response.usage.input_tokens
        output_tokens += response.usage.output_tokens
        log.append({"role": "assistant", "content": [block_to_log(b) for b in response.content]})

        if response.stop_reason in ("refusal", "max_tokens"):
            stop = "refusal" if response.stop_reason == "refusal" else "truncated"
            break

        # Pass the content back unchanged so thinking blocks stay valid.
        messages.append({"role": "assistant", "content": response.content})
        tool_uses = [b for b in response.content if b.type == "tool_use"]

        if not tool_uses:
            if nudged:
                break
            nudged = True
            reminder = "Please finish by calling submit_answer."
            messages.append({"role": "user", "content": reminder})
            log.append({"role": "user", "content": reminder})
            continue

        results = []
        for block in tool_uses:
            if block.name == "submit_answer":
                submission = dict(block.input)
                continue
            query = str(block.input.get("query", "")) if block.name == "run_sql" else ""
            if block.name != "run_sql":
                ok, text = False, f"unknown tool: {block.name}"
            elif transient_pending and not is_schema_query(query):
                transient_pending = False
                ok, text = False, TRANSIENT_MESSAGE
            else:
                ok, text = execute(conn, query)
            sql_calls += 1
            errors_seen += 0 if ok else 1
            results.append(tool_result(block.id, ok, text, condition))
        if submission is not None:
            break
        messages.append({"role": "user", "content": results})
        log.append({"role": "user", "content": results})

    conn.close()
    expected = expected_value(task)
    outcome = stop or classify(task, submission, expected)
    return {
        "task": task["id"], "kind": task["kind"], "condition": condition,
        "outcome": outcome, "success": outcome in ("correct", "correct_abstain"),
        "submission": submission, "expected": expected,
        "sql_calls": sql_calls, "errors_seen": errors_seen,
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "transcript": log,
    }


# ---------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", default="claude-opus-5-5", help="comma-separated model IDs, or 'mock'")
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--reps", type=int, default=5, help="repetitions per task and condition")
    parser.add_argument("--effort", default="medium", help="output_config.effort for every model")
    parser.add_argument("--tasks", default=str(HERE / "tasks.json"))
    parser.add_argument("--out", default="results.jsonl")
    parser.add_argument("--limit", type=int, default=0, help="stop after this many trials (0 = all)")
    args = parser.parse_args()

    tasks = json.loads(Path(args.tasks).read_text(encoding="utf-8"))
    conditions = [c for c in args.conditions.split(",") if c]
    unknown = [c for c in conditions if c not in CONDITIONS]
    if unknown:
        parser.error(f"unknown condition(s): {unknown}")
    models = [m for m in args.models.split(",") if m]

    out_path = Path(args.out)
    done = set()
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r["outcome"] != "api_error":  # failed calls are tried again on the next run
                    done.add((r["model"], r["task"], r["condition"], r["rep"]))

    plan = [(m, t, c, rep) for m in models for t in tasks for c in conditions for rep in range(args.reps)]
    plan = [p for p in plan if (p[0], p[1]["id"], p[2], p[3]) not in done]
    random.Random(0).shuffle(plan)  # interleave conditions so drift over time does not line up with one of them
    if args.limit:
        plan = plan[: args.limit]
    print(f"{len(plan)} trials to run, {len(done)} already in {out_path}")

    client = None
    anthropic = None
    if any(m != "mock" for m in models):
        import anthropic  # imported here so the mock mode needs no dependencies
        client = anthropic.Anthropic(max_retries=5)

    with out_path.open("a", encoding="utf-8") as out:
        for n, (model_id, task, condition, rep) in enumerate(plan, 1):
            model = MockModel(task) if model_id == "mock" else ClaudeModel(client, model_id, args.effort)
            started = time.time()
            try:
                record = run_trial(model, task, condition)
            except Exception as exc:  # narrowed below; anything that is not an API failure is a bug and is re-raised
                if anthropic is None or not isinstance(exc, anthropic.APIError):
                    raise
                if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError)):
                    print(f"stopping: {type(exc).__name__}: {exc}", file=sys.stderr)
                    return 2
                # Rate limits and server errors were already retried by the SDK; record and move on.
                record = {
                    "task": task["id"], "kind": task["kind"], "condition": condition,
                    "outcome": "api_error", "success": False, "error": f"{type(exc).__name__}: {exc}",
                }
            record.update({"model": model_id, "rep": rep, "effort": args.effort, "seconds": round(time.time() - started, 1)})
            out.write(json.dumps(record) + "\n")
            out.flush()
            print(f"[{n}/{len(plan)}] {model_id} {task['id']} {condition} rep {rep}: {record['outcome']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
