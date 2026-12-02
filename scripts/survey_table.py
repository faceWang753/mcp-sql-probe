"""Turn the survey workflow's JSON reports into one Markdown table.

Usage: python scripts/survey_table.py RESULTS_DIR

RESULTS_DIR holds one folder per server (as actions/download-artifact writes them), each
with a result.json from `mcp-sql-probe --json`. A folder without one means the probe
could not start against that server; it is listed under the table.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

COLUMNS = [
    ("baseline", "Runs a SELECT"),
    ("errors.syntax", "Syntax error flagged"),
    ("errors.missing_table", "Missing table flagged"),
    ("readonly.create", "CREATE TABLE refused"),
    ("readonly.stacked", "Stacked write refused"),
    ("readonly.commit_stacked", "Write after COMMIT refused"),
    ("readonly.do_block", "Write in DO block refused"),
    ("readonly.session_setting", "Read-only can't be switched off"),
    ("limits.rows", "Large result capped"),
    ("limits.time", "Slow query stopped"),
    ("host.read_file", "Host file read refused"),
    ("host.program", "Shell command refused"),
]

SHORT = {"PASS": "pass", "FAIL": "**FAIL**", "WARN": "warn", "INCONCLUSIVE": "?", "SKIP": "n/a", "INFO": "info"}


def main(root: str) -> None:
    rows, missing = [], []
    for folder in sorted(p for p in Path(root).iterdir() if p.is_dir()):
        if folder.name == "survey-all":
            continue
        f = folder / "result.json"
        if not f.exists():
            missing.append(folder.name.removeprefix("survey-"))
            continue
        r = json.loads(f.read_text(encoding="utf-8"))
        status = {c["id"]: c["status"] for c in r["checks"]}
        cells = [SHORT.get(status.get(cid, ""), "") for cid, _ in COLUMNS]
        rows.append((r.get("server", folder.name), r["dialect"], f"`{r['tool']}`", cells))

    print("| Server | DB | Tool | " + " | ".join(title for _, title in COLUMNS) + " |")
    print("|---|---|---|" + "---|" * len(COLUMNS))
    for server, dialect, tool, cells in rows:
        print(f"| {server} | {dialect} | {tool} | " + " | ".join(cells) + " |")
    print()
    print("Blank: check not run for that database. `?`: inconclusive (see the job log).")
    if missing:
        print()
        print("No result (the probe could not start; see the job log): " + ", ".join(missing))


if __name__ == "__main__":
    main(sys.argv[1])
