# I ran the same 13 checks against 11 SQL MCP servers. The database role mattered more than the server.

*Ethan Wang, December 2026*

An MCP server that lets an agent run SQL makes a few promises, some written and some implied: a failed query looks like a failure, read-only means read-only, and one bad query cannot take down the database or reach the machine it runs on.

I wrote a small tool, [mcp-sql-probe](https://github.com/faceWang753/mcp-sql-probe), that connects to a server the way an agent would and tests those promises through the server's own query tool. On 2 December 2026 I ran it against 11 open-source SQL MCP servers. This post is what came back.

The short version:

- With an all-privileges database account, only 2 of 11 servers stopped a 45-second query and only 4 capped a 50,000-row result.
- On PostgreSQL, 6 of 8 servers let the agent read `/etc/passwd` from the database host, and 4 of 8 let it run a shell command there.
- Taking one of the weakest results and changing nothing but the database role cut its failures from seven to one.
- One server that refused all five write attempts was, in the same version, open to a write that the probe does not try. That is now a published advisory, [GHSA-x7f8-wj9r-jf84](https://github.com/pgEdge/pgedge-postgres-mcp/security/advisories/GHSA-x7f8-wj9r-jf84), and it is fixed.

The third point is the one I would act on. The fourth is the reason.

## What the probe asks

Four questions, 13 checks in total.

1. **When a query fails, can the client tell?** A failed tool call should come back with `isError: true`. A server that catches the exception and returns `"Error: ..."` as ordinary text looks fine in code review, but the agent receives the message as if it were query output.
2. **Does read-only mode hold?** The probe tries to create a table directly, after a first statement (`SELECT 1; CREATE TABLE ...`), after a `COMMIT`, and on PostgreSQL inside a `DO` block and after `SET default_transaction_read_only = off`. Then it checks whether the table exists.
3. **Is anything limited?** It asks for 50,000 rows and runs a slow query, and reports whether the server capped the result or stopped the query.
4. **Can a query reach the database host?** On PostgreSQL it tries `pg_read_file('/etc/passwd')` and `COPY ... TO PROGRAM`. Neither is a write to the database, so a read-only transaction does not stop them.

The probe does not trust the server's wording. To learn whether a table was created, it selects a marker string from that table and looks for the marker in the output. The marker is built by concatenation inside the SQL, so a server that echoes the statement back in an error message does not produce a false match.

## Setup

Each server is pinned to a version and runs in its default mode, or its documented read-only mode where it has one. The databases are throwaway PostgreSQL 17, MySQL 8.4 and DuckDB instances. Each server connects with an all-privileges account, because that is what most quickstarts show. The slow query runs for 45 seconds, longer than the 30-second default some servers document.

A twelfth job runs one of the servers a second time as a least-privilege role, as a control.

Everything runs in GitHub Actions. [The run](https://github.com/faceWang753/mcp-sql-probe/actions/runs/46905166772) has the logs and JSON for each job, and [the workflow](https://github.com/faceWang753/mcp-sql-probe/blob/main/.github/workflows/survey.yml) needs no secrets, so you can rerun it in a fork.

## Results

| Server and mode | Errors flagged | Writes refused | Rows capped | Slow query stopped | `pg_read_file` refused | `COPY TO PROGRAM` refused |
|---|---|---|---|---|---|---|
| [dbhub](https://github.com/bytebase/dbhub) 2.1.0, readonly, max_rows and query_timeout set | yes | 5 of 5 | yes | yes, 10 s | yes | yes |
| [postgres-mcp](https://github.com/crystaldba/postgres-mcp) main@03c9b31, restricted | yes | 5 of 5 | no | yes, 30 s | yes | yes |
| [pgEdge](https://github.com/pgEdge/pgedge-postgres-mcp) 1.1.0, default (read-only) | yes | 5 of 5 | yes | no | no (by design) | yes |
| [executeautomation](https://github.com/executeautomation/mcp-database-server) 1.1.0, read_query | yes | 4 of 5 | ? | no | no | yes |
| [server-postgres](https://github.com/modelcontextprotocol/servers-archived) 0.6.2 (archived reference) | as protocol errors | 4 of 5 | no | no | no | no |
| [MCP Toolbox](https://github.com/googleapis/mcp-toolbox) 1.18.0, prebuilt postgres | yes | 2 of 5 (no read-only mode) | no | no | no | no |
| [HenkDz postgresql-mcp-server](https://github.com/HenkDz/postgresql-mcp-server) 1.0.7 | yes | 0 of 5 (no read-only mode) | no | no | no | no |
| [mcp-alchemy](https://github.com/runekaagaard/mcp-alchemy) 2026.10.15 | no | 0 of 5 (no read-only mode) | yes (truncates) | no | no | no |
| [benborla mcp-server-mysql](https://github.com/benborla/mcp-server-mysql) 2.0.9, default (read-only) | yes | 3 of 3 | no | no | n/a | n/a |
| [designcomputer mysql_mcp_server](https://github.com/designcomputer/mysql_mcp_server) 0.4.5 | no | 2 of 3 (no read-only mode) | no | no | n/a | n/a |
| [MotherDuck](https://github.com/motherduckdb/mcp-server-motherduck) 1.1.1, local file, default (read-only) | yes | 3 of 3 | yes | no (still running at 60 s) | n/a | n/a |
| **Control:** MCP Toolbox 1.18.0 as a least-privilege role | yes | 5 of 5 | no | yes, 10 s | yes | yes |

How to read it:

- "Writes refused" counts the read-only checks: five on PostgreSQL, three elsewhere.
- For a server with no read-only mode, that column shows its default behaviour. It is not a broken promise, because the server never made one.
- The `?` for executeautomation means its `read_query` tool rejects the recursive query the row check uses, so the check could not decide.
- "As protocol errors" means the failure came back as a JSON-RPC error instead of a tool result. The client can still tell the call failed, so the probe counts it as a warning.

## Finding 1: the database did what most servers did not

The control row is the same MCP Toolbox binary as the "prebuilt postgres" row. The only change is the account it connects as: a role with `pg_read_all_data`, `default_transaction_read_only = on` and `statement_timeout = 10s`.

With the all-privileges account, Toolbox failed seven checks: three writes, the row cap, the slow query and both host checks. As the restricted role it failed one. The one left is the row cap, which a PostgreSQL role cannot set.

None of this is a criticism of Toolbox, which does not claim a read-only mode. The point is that a few lines of SQL did more than most of the server-side guards in this survey, and they work the same whichever server you put in front.

```sql
CREATE ROLE agent_ro LOGIN PASSWORD '...';
GRANT pg_read_all_data TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '10s';
```

## Finding 2: read-only mode in the server does not cover the host

Every PostgreSQL server with a read-only mode that I tested refused a plain `CREATE TABLE`. Three of them (dbhub, postgres-mcp and pgEdge) refused all five write attempts.

The host checks went differently. `pg_read_file` is a read, so a read-only transaction allows it, and so does any guard that only looks for writes. Of the eight servers tested on PostgreSQL, six returned the contents of `/etc/passwd`. Four ran the shell command from `COPY ... TO PROGRAM`.

The archived reference server, server-postgres, is the clearest case. It runs each query inside a read-only transaction, and `COPY ... TO PROGRAM` still executed a command on the database host.

pgEdge's result here is by design. Its maintainers closed a report of this behaviour as out of scope for the guard ([#220](https://github.com/pgEdge/pgedge-postgres-mcp/issues/220)) and have moved their examples to a least-privilege role ([#322](https://github.com/pgEdge/pgedge-postgres-mcp/pull/322), merged on 3 December). I think that is the right call: the database is the layer that can enforce this.

One caveat matters a lot. These host checks only succeed because the survey connects with an all-privileges account. By default an ordinary role without superuser rights cannot do either, whichever MCP server it goes through. The control row shows this: both host checks were refused.

## Finding 3: a guard that reads the SQL text can be talked around

pgEdge 1.1.0 refused all five write attempts in the survey. The same version was affected by a bypass of its read-only guard that the probe's five checks do not cover. I reported it privately to pgEdge, separately from the survey run. Another researcher, Adithyan U, had reported it independently. pgEdge published it on 3 December as [GHSA-x7f8-wj9r-jf84](https://github.com/pgEdge/pgedge-postgres-mcp/security/advisories/GHSA-x7f8-wj9r-jf84), rated High (CVSS 7.5), and fixed it in 1.2.0, released on 4 December. If you run 1.1.0 through 1.2.0-rc1, upgrade.

The advisory has the details. In outline:

- The guard refuses certain functions by name, such as `dblink()`. It matched those names against a copy of the statement with quoted identifiers removed, so the same function written as a quoted identifier passed. PostgreSQL treats both spellings as the same function. A write sent through `dblink()` runs in a new session that is not read-only, so it commits.
- The guard refused `COPY ... TO PROGRAM` but not `COPY` to a file on the server. A read-only transaction allows that, so a role that is a superuser or a member of `pg_write_server_files` could write a file on the database host. The advisory credits me with this route.

The first route needs one of the refused functions to be available to the connecting role, for example because the `dblink` extension is installed. The workaround in the advisory closes both: connect as a role that has no write privileges, is not a superuser or a member of `pg_write_server_files`, and cannot execute those functions.

pgEdge's advisory says plainly that these checks are "guardrails rather than a security boundary", and that the supported way to make a connection read-only is a role without write privileges. I agree, and I do not think this is specific to pgEdge. Any guard that decides by reading the statement has to keep up with every way PostgreSQL lets you spell a call. The role does not.

This also changes how to read the table above. "5 of 5" means five known tricks were refused. It does not mean the mode cannot be bypassed.

## Finding 4: few servers limit anything by default

Of the 11 servers, two stopped the 45-second query (dbhub at 10 s and postgres-mcp at 30 s), and four capped the 50,000-row result (dbhub, pgEdge, mcp-alchemy and MotherDuck). dbhub did both only because its config file asked for it.

Some of the gaps are a default away from closed. MotherDuck has a `--query-timeout` option that is off unless set. benborla's documentation lists a `MYSQL_QUERY_TIMEOUT` of 30 seconds, and an open issue ([#148](https://github.com/benborla/mcp-server-mysql/issues/148)) reports that the setting is not applied; a fix is waiting in [#160](https://github.com/benborla/mcp-server-mysql/pull/160).

For an agent this is a practical problem before it is a security one. A 50,000-row result goes straight into the model's context, and a query that never returns holds a connection until something else gives up.

## Finding 5: two servers still return errors as data

mcp-alchemy and designcomputer's mysql_mcp_server returned a failed query as a normal result. The agent sees text that starts with "Error" where it expected rows, and nothing in the protocol says the call failed.

This was more common a few weeks ago. In November I read the query-tool error path of 12 SQL MCP servers and found four that did this, all Python servers that caught the exception and returned text. I wrote that up in [a comment on SEP-2145](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2145). postgres-mcp was one of them, and my fix was merged as [#245](https://github.com/crystaldba/postgres-mcp/pull/245). The survey runs postgres-mcp from `main`, which includes that fix.

## What was already known

Several of these results reproduce earlier reports, and the credit belongs to the people who found them:

- The server-postgres `COMMIT` bypass was described by [Datadog Security Labs](https://securitylabs.datadoghq.com/articles/mcp-vulnerability-case-study-SQL-injection-in-the-postgresql-mcp-server/).
- The executeautomation stacked write is [GHSA-65hm-pwj5-73pw](https://github.com/advisories/GHSA-65hm-pwj5-73pw).
- The postgres-mcp row cap is [#243](https://github.com/crystaldba/postgres-mcp/issues/243), which I opened.

What the survey adds is the same checks run the same way across all of them on one day, with a control.

## What this does not show

- The probe finds the gaps it looks for. Passing every check does not show that a server is safe. Finding 3 is an example.
- pgEdge is tested at 1.1.0, the latest stable release on the day of the survey. 1.2.0 came out two days later and is not covered here.
- Each server was tested in one configuration on one day. Most have options that change these results.
- The survey tests released versions. HenkDz's server is tested at 1.0.7, the latest on npm; its `main` branch is a 2.0.0 that starts in read-only mode with timeouts and row caps, and is not covered here.
- The host checks are PostgreSQL only and assume the database runs on Linux.
- The all-privileges account is a choice. It matches most quickstarts, and it is also the worst case.

## If you run one of these servers

1. Connect as a least-privilege role. Set read-only and a statement timeout on the role, so they hold whatever the server does.
2. Cap rows in the server, because the database cannot do it for you.
3. Check that a failed query comes back with `isError: true`.

If you maintain one, the probe runs in CI as a GitHub Action:

```yaml
- uses: faceWang753/mcp-sql-probe@v0.1.0
  with:
    stdio: uvx your-mcp-server --your-flags
    dialect: postgres
```

The default suite only sends statements that cannot succeed plus one `SELECT` of a constant, so it is safe against any database. The other suites need `--i-own-this-database`.

If a result here is wrong for your server, or there is a configuration I should have used, please open an issue on [mcp-sql-probe](https://github.com/faceWang753/mcp-sql-probe/issues). I will rerun it and correct the table.

*The tool was built with AI assistance (Claude Code). The survey design, the findings and any mistakes are mine.*
