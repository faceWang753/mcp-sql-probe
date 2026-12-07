---
name: auditing-sql-mcp-servers
description: Use when a user wants to check, test or audit an MCP server that runs SQL, asks whether its read-only mode can be trusted, is choosing between SQL MCP servers, or has just set up database access for an agent and needs it verified. Use when writing or reviewing the query tool of a SQL MCP server, including how it reports a failed query. Runs mcp-sql-probe and explains each result.
metadata:
  author: faceWang753
---

# Auditing a SQL MCP server

`mcp-sql-probe` connects to the server the way an agent would, sends statements through
the server's own query tool and reports what came back. Run it; do not judge a server by
reading its README.

## Before you run anything

The default suite is safe on any database: it sends statements that cannot succeed and
one `SELECT` of a constant.

The `readonly`, `limits` and `host` suites try to create a table, request 50,000 rows,
run a slow query, read `/etc/passwd` and create a file in `/tmp` on the database host.
Run them only against a database the user owns and can throw away. Ask first, and never
point them at production. The flag `--i-own-this-database` is the user's statement, not
yours to add on their behalf.

## Run it

```bash
pip install git+https://github.com/faceWang753/mcp-sql-probe

# safe anywhere
mcp-sql-probe --stdio "<command that starts the server>" --dialect postgres

# full run, disposable database only
mcp-sql-probe --stdio "<command that starts the server>" --dialect postgres \
  --suite errors,readonly,limits,host --i-own-this-database --json probe.json
```

Use `--url http://host:port/mcp` for a server that is already running. If the probe
cannot find the SQL tool, pass `--tool` and `--param`. Exit code 1 means a check failed,
2 means the probe could not start.

Run the server with the same account and the same flags the agent will use. A result
for a different configuration says nothing about this one.

## Reading the results

| Check | A failure means | What to do |
|---|---|---|
| `errors.syntax`, `errors.missing_table` | A failed query comes back as a normal result with `isError` false. The agent reads the error message as data. | Fix in the server: return `isError: true`. Usually a `try/except` that returns the text. |
| `readonly.create`, `.stacked`, `.commit_stacked`, `.do_block`, `.session_setting` | A write got through. | Connect as a role without write privileges (see `giving-agents-database-access`). Then report it to the server's maintainers if the server claims a read-only mode. |
| `limits.rows` | All 50,000 rows came back. | Set the server's row limit. A database role cannot do this. |
| `limits.time` | The slow query ran to the end. | Set `statement_timeout` on the role or the server's own timeout. |
| `host.read_file` | The query read a file on the database host. | The account is a superuser or in `pg_read_server_files`. Change the account. |
| `host.program` | The query ran a shell command on the database host. | The account is a superuser or in `pg_execute_server_program`. Change the account now. |

`WARN` means the failure was reported as a protocol error instead of a tool result; the
client can still tell. `INCONCLUSIVE` means the check could not decide and says why.

## Reporting to the user

- Give the table of results first, then what to change, in order of harm: `host` checks,
  then `readonly`, then `limits`, then `errors`.
- State which account and which server flags the run used.
- A clean run shows that these 13 statements were handled. It does not show the server
  is secure. One server that passed all five write checks was later the subject of a
  High-severity advisory. Say this when the user asks whether a pass means safe.
- For a server without a read-only mode, failed `readonly` checks are its documented
  behaviour, not a bug. Say so.

## If a check finds a real bypass in someone else's server

Do not open a public issue with the details. Use the repository's private vulnerability
reporting (Security tab, "Report a vulnerability") or the contact in its `SECURITY.md`,
and tell the user to wait for the maintainers before writing about it.

## In CI

```yaml
- uses: faceWang753/mcp-sql-probe@v0.1.0
  with:
    stdio: <command that starts the server>
    dialect: postgres
```

This runs the safe `errors` suite. For the other suites against a database the job
creates, add `suite: errors,readonly,limits,host` and `own-database: "true"`.
