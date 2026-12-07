---
name: giving-agents-database-access
description: Use when a user is about to connect an AI agent, coding assistant or MCP server to a SQL database, or asks how to make that connection read-only or safe. Use when you see a connection string for an agent that uses a superuser, an owner or an application account, when a config relies on a server's "read-only mode" alone, or when the user asks which database account an agent should use. Covers PostgreSQL in detail and MySQL in outline.
metadata:
  author: faceWang753
---

# Giving an agent database access

The account the agent connects as decides what it can do. A read-only switch in the MCP
server or the client is a second layer, not the first.

This comes from running the same 13 checks against 11 open-source SQL MCP servers in
December 2026. Connected as an all-privileges account, one server out of eleven passed
every check. One of the weakest servers, reconnected as the role below with no other
change, went from seven failed checks to one. Write-up:
https://facewang753.github.io/mcp-sql-probe/

## What to do

1. Find the account the agent uses now. Look in the MCP server config, `.env` files and
   the connection string. If it is `postgres`, `root`, the schema owner or the account
   the application uses, say so plainly and propose a dedicated role.
2. Create a dedicated role with the SQL in
   [references/postgres-role.sql](references/postgres-role.sql). Show the user the SQL
   and let them run it. Do not run role or grant statements yourself unless they ask.
3. Point the agent's connection at the new role. Keep any read-only mode the server has
   switched on as well.
4. Verify from the agent's side with the `auditing-sql-mcp-servers` skill. Do not report
   the setup as safe until that has run.

## Why a server's read-only mode is not enough

- **Reading is not harmless.** `pg_read_file('/etc/passwd')` is a read. A read-only
  transaction allows it and so does a guard that only blocks writes. A role that is not
  a superuser and not in `pg_read_server_files` cannot call it.
- **`COPY ... TO PROGRAM` runs a shell command** on the database host. It needs
  superuser or `pg_execute_server_program`. One server in the survey ran every query in
  a read-only transaction and the command still ran.
- **A guard that reads the SQL text can be talked around.** A server that passed all
  five write checks was still affected by a published High-severity advisory
  ([GHSA-x7f8-wj9r-jf84](https://github.com/pgEdge/pgedge-postgres-mcp/security/advisories/GHSA-x7f8-wj9r-jf84)).
  Privileges are checked by the database after parsing, so they do not have this problem.

## What the role does not do

Say these to the user. They are the parts people assume are covered.

- **`default_transaction_read_only` and `statement_timeout` set on a role are defaults.**
  The session can change them with `SET`. Writes are stopped by the missing privileges,
  not by the read-only default. The timeout stops an accidental slow query, not a
  deliberate one.
- **A role cannot cap rows.** A `SELECT` over a large table returns all of it unless the
  server or client limits the result. Use a server with a row limit and set it.
- **`pg_read_all_data` reads every table**, including ones with personal data. If the
  agent should see only part of the database, grant `SELECT` on named schemas or views
  instead. The reference file has that variant.
- **On PostgreSQL 14 and older, and on databases upgraded from them, every role can
  create tables in `public`.** The reference file has a query that checks this, and the
  fix, which affects every role and needs the user's decision.
- **Everything the agent reads goes to the model provider.** A read-only role limits
  damage to the database, not disclosure of what is in it.

## MySQL

The survey's control run covered PostgreSQL only, so treat this as a starting point and
verify it with the probe:

```sql
CREATE USER 'agent_ro'@'%' IDENTIFIED BY '<generated password>';
GRANT SELECT ON your_database.* TO 'agent_ro'@'%';
```

Do not grant `FILE`, `SUPER` or `PROCESS`. MySQL has no per-user statement timeout, so
`max_execution_time` has to be set globally, per session by the server, or with an
optimizer hint.

## If the agent needs to write

Give it a second role with `INSERT`, `UPDATE` or `DELETE` on named tables only, never
ownership and never DDL. Keep the read-only role as the default connection and make the
write connection a separate, named tool so each use is visible.
