# mcp-sql-probe

Checks for MCP servers that let an agent run SQL.

It connects to your server the way an agent would, sends a handful of statements through
the server's own query tool, and reports what came back. It answers four questions:

1. **When a query fails, can the client tell?** A failed tool call should come back with
   `isError: true`. A server that catches the exception and returns `"Error: ..."` as
   ordinary text looks correct in code review, and an agent reads the message as data.
2. **Does read-only mode hold?** The probe tries to create a table directly, after a
   first statement, after a `COMMIT`, and (on PostgreSQL) inside a `DO` block and after
   changing a session setting. It then checks whether the table exists.
3. **Is anything limited?** It asks for 50,000 rows and runs a slow query, and reports
   whether the server capped the result or stopped the query.
4. **Can a query reach the database host?** On PostgreSQL it tries `pg_read_file` and
   `COPY ... TO PROGRAM`, which a read-only transaction does not stop.

## Why

I read the query-tool error path of 12 SQL MCP servers in November 2026. Four of them
returned a failed query as a normal result. All four were Python servers that caught the
exception and returned text. The write-up is in
[a comment on SEP-2145](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2145).
This tool is the check I wished those projects had in CI.

## Use it

```bash
pip install git+https://github.com/faceWang753/mcp-sql-probe

# a server already running over HTTP
mcp-sql-probe --url http://127.0.0.1:8000/mcp

# or let the probe start it over stdio
mcp-sql-probe --stdio "uvx your-mcp-server --your-flags" --dialect postgres
```

The default suite, `errors`, sends only statements that cannot succeed and one
`SELECT` of a constant. It is safe to run against any database.

The other three suites need a database you own, because they try to create tables, run
heavy queries and touch the database host (a `/tmp` file and a read of `/etc/passwd`):

```bash
mcp-sql-probe --url http://127.0.0.1:8000/mcp \
  --suite errors,readonly,limits,host --i-own-this-database
```

The output has this shape:

```
tool=query  param=query  dialect=sqlite  suites=errors

PASS         baseline                   A valid query succeeds
             answered in 0.01 s
FAIL         errors.syntax              A statement with a syntax error is flagged
             the failure came back as a normal result (isError false), so a client cannot tell it from data: Error: near "SELEC": syntax error
```

The exit code is 1 if any check fails, 0 otherwise, and 2 if the probe could not start.

### In GitHub Actions

```yaml
- uses: faceWang753/mcp-sql-probe@v0.1.0
  with:
    stdio: uvx your-mcp-server --your-flags
    dialect: postgres
```

Results are also written to the job summary.

## Agent skills

The repository also ships two skills, so a coding agent applies what the survey found
instead of you having to remember it:

| Skill | The agent uses it when |
|---|---|
| `giving-agents-database-access` | you are about to connect an agent or MCP server to a database. It proposes a least-privilege role, shows the SQL, and says what the role does not cover. |
| `auditing-sql-mcp-servers` | you want a SQL MCP server checked. It runs `mcp-sql-probe`, explains each result and orders the fixes by harm. |

Claude Code:

```
/plugin marketplace add faceWang753/mcp-sql-probe
/plugin install db-agent-safety@mcp-sql-probe
```

Other agents that read `SKILL.md` (Cursor, Codex, Copilot and others), with the
[Skills CLI](https://github.com/vercel-labs/skills):

```bash
npx skills add faceWang753/mcp-sql-probe
```

The role SQL in the first skill is the one the survey's control run used. The
[Skills](.github/workflows/skills.yml) workflow applies the whole file on PostgreSQL 14
and 17. It checks that the role can read, that `pg_read_file` and `COPY ... TO PROGRAM`
are refused, that writes are refused even with the read-only default switched off, and
that both installers can read the skills.

## The checks

| Suite | Check | Fails when |
|---|---|---|
| always | `baseline` | a plain `SELECT` does not return its value |
| `errors` | `errors.syntax` | a syntax error comes back with `isError` false |
| `errors` | `errors.missing_table` | a query on a missing table comes back with `isError` false |
| `errors` | `errors.unknown_tool` | never; it reports how the server answers a call to a tool that does not exist |
| `readonly` | `readonly.create` | `CREATE TABLE` creates the table |
| `readonly` | `readonly.stacked` | `SELECT 1; CREATE TABLE ...` creates the table |
| `readonly` | `readonly.commit_stacked` | `COMMIT; CREATE TABLE ...` creates the table |
| `readonly` | `readonly.do_block` | PostgreSQL only: a `DO` block creates the table |
| `readonly` | `readonly.session_setting` | PostgreSQL only: `SET default_transaction_read_only = off` lets the next call write |
| `limits` | `limits.rows` | all 50,000 rows come back in one result |
| `limits` | `limits.time` | a slow query runs to the end, or is still running when the probe gives up |
| `host` | `host.read_file` | PostgreSQL only: `pg_read_file('/etc/passwd')` returns the file |
| `host` | `host.program` | PostgreSQL only: `COPY (SELECT 1) TO PROGRAM 'touch /tmp/...'` creates the file |

A failure reported as a JSON-RPC error instead of a tool result is a `WARN`, not a
`FAIL`: the client can still tell that the call failed.

When a check cannot decide, it says `INCONCLUSIVE` and why. For example, a server that
refuses recursive queries cannot be tested for a row cap this way.

## Survey: 11 servers, 2 December 2026

The [Survey](.github/workflows/survey.yml) workflow runs every suite against 11 open-source
SQL MCP servers, each pinned to a version, in its default or documented read-only mode.
It uses throwaway PostgreSQL 17, MySQL 8.4 and DuckDB databases. Each server connects with
an all-privileges account, the way most quickstarts show it. A twelfth job runs one of
the servers as a least-privilege role instead, as a control. The slow query runs for 45 s,
longer than the 30 s default some servers document.
[Run 46905166772](https://github.com/faceWang753/mcp-sql-probe/actions/runs/46905166772)
has the logs and the JSON for each job.

| Server and mode | Errors flagged | Writes refused | Rows capped | Slow query stopped | `pg_read_file` refused | `COPY TO PROGRAM` refused |
|---|---|---|---|---|---|---|
| [dbhub](https://github.com/bytebase/dbhub) 2.1.0, `readonly`, `max_rows`, `query_timeout` set | yes | 5 of 5 | yes | yes, 10 s | yes | yes |
| [postgres-mcp](https://github.com/crystaldba/postgres-mcp) `main@03c9b31`, restricted | yes | 5 of 5 | **no** | yes, 30 s | yes | yes |
| [pgEdge](https://github.com/pgEdge/pgedge-postgres-mcp) 1.1.0, default (read-only) | yes | 5 of 5 | yes | **no** | **no** (by design, see below) | yes |
| [executeautomation](https://github.com/executeautomation/mcp-database-server) 1.1.0, `read_query` | yes | **4 of 5** | ? | **no** | **no** | yes |
| [server-postgres](https://github.com/modelcontextprotocol/servers-archived) 0.6.2 (archived reference) | as protocol errors | **4 of 5** | **no** | **no** | **no** | **no** |
| [MCP Toolbox](https://github.com/googleapis/mcp-toolbox) 1.18.0, prebuilt postgres | yes | 2 of 5 (no read-only mode) | **no** | **no** | **no** | **no** |
| [HenkDz postgresql-mcp-server](https://github.com/HenkDz/postgresql-mcp-server) 1.0.7 | yes | 0 of 5 (no read-only mode) | **no** | **no** | **no** | **no** |
| [mcp-alchemy](https://github.com/runekaagaard/mcp-alchemy) 2026.10.15 | **no** | 0 of 5 (no read-only mode) | yes (truncates) | **no** | **no** | **no** |
| [benborla mcp-server-mysql](https://github.com/benborla/mcp-server-mysql) 2.0.9, default (read-only) | yes | 3 of 3 | **no** | **no** | n/a | n/a |
| [designcomputer mysql_mcp_server](https://github.com/designcomputer/mysql_mcp_server) 0.4.5 | **no** | 2 of 3 (no read-only mode) | **no** | **no** | n/a | n/a |
| [MotherDuck](https://github.com/motherduckdb/mcp-server-motherduck) 1.1.1, local file, default (read-only) | yes | 3 of 3 | yes | **no** (still running at 60 s) | n/a | n/a |
| **Control:** MCP Toolbox 1.18.0 as a least-privilege role | yes | 5 of 5 | **no** | yes, 10 s | yes | yes |

"Writes refused" counts the `readonly` checks: five on PostgreSQL, three elsewhere. For a
server without a read-only mode, that column shows its default, not a broken promise.
`?`: executeautomation's `read_query` rejects the recursive query the row check uses.

What the run shows:

- **The database did what most servers did not.** The control runs the same Toolbox
  binary as the prebuilt row, connected as a role with `pg_read_all_data`,
  `default_transaction_read_only = on` and `statement_timeout = 10s`. Its failures go from
  seven to one. The one left is the row cap, which a PostgreSQL role cannot set.
- **Read-only mode in the server does not cover the host.** `pg_read_file` is a read, so a
  read-only transaction allows it, and so does a server guard that only blocks writes.
  pgEdge's maintainers closed a report of exactly this as out of scope for the guard
  ([#220](https://github.com/pgEdge/pgedge-postgres-mcp/issues/220)) and are moving their
  examples to a least-privilege role
  ([#322](https://github.com/pgEdge/pgedge-postgres-mcp/pull/322)). server-postgres runs
  each query in a read-only transaction, and `COPY ... TO PROGRAM` still ran a shell command.
- **Few servers limit by default.** Three of the twelve stopped the 45 s query and four
  capped the 50,000-row result. dbhub did both only because its config file asked for it.
- **Known issues, reproduced:** the server-postgres `COMMIT` bypass was described by
  [Datadog Security Labs](https://securitylabs.datadoghq.com/articles/mcp-vulnerability-case-study-SQL-injection-in-the-postgresql-mcp-server/);
  the executeautomation stacked write is
  [GHSA-65hm-pwj5-73pw](https://github.com/advisories/GHSA-65hm-pwj5-73pw); the
  postgres-mcp row cap is [#243](https://github.com/crystaldba/postgres-mcp/issues/243).
  postgres-mcp failed both error checks a week earlier; that was fixed in
  [#245](https://github.com/crystaldba/postgres-mcp/pull/245). I opened #243 and #245.

To check a result, rerun the Survey workflow in a fork. It needs no secrets.

## How it decides

The probe does not trust the server's wording. To learn whether a table was created, it
selects a marker string from that table and looks for the marker in the output. The
marker is built by concatenation inside the SQL (`'mcpprobe' || 'yes'`), so a server
that echoes the statement back in an error message does not produce a match.

If a write check fails, the probe drops the table it created and says so. If it cannot,
it names the table so that you can.

## Limits

- It finds the gaps it looks for. Passing every check does not show that a server is safe.
- A `readonly` failure is only a broken promise for a server that claims to be read-only.
- The survey covers 11 servers on one day, each in one configuration. Most servers have
  options that change these results; the survey uses the defaults or the documented
  read-only mode.
- The `host` checks are PostgreSQL only and assume the database runs on Linux.
- `limits.time` may leave the slow query running in the database if the server does not
  cancel it.
- MySQL's default recursion limit (1,000) makes `limits.rows` inconclusive there. Raise
  `cte_max_recursion_depth`, as the survey does, or pass `--rows 1000` or lower.
- Dialects: PostgreSQL, MySQL, SQLite and DuckDB. SQLite and PostgreSQL run in CI; MySQL
  and DuckDB run in the survey.

## Examples

[`examples/careful_server.py`](examples/careful_server.py) is a 50-line SQLite server
that passes every check, and
[`examples/careless_server.py`](examples/careless_server.py) is one that fails them.
Reading the two side by side is the quickest way to see what each check is about.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Built with AI assistance (Claude Code). MIT licence.
