# crewdb roles and service table grants

## Overview

The crewdb container hosts one PostgreSQL database shared by several services. Only crewdb
itself and the django_app test suite use the superuser (`DB_USER`). Every service connects
with a role of its own:

| Service   | Role (env var)       | Access                                                      |
|-----------|----------------------|-------------------------------------------------------------|
| django_app | `DJANGO_DB_USER`    | Owns the objects in `public` and runs the migrations; `CREATE` on `public` and the database. Not a superuser, no `CREATEDB`; `search_path` is `public` |
| manager   | `MANAGER_DB_USER`    | The tables its retention, schedule and cleanup jobs touch   |
| knowledge | `KNOWLEDGE_DB_USER`  | RAG configuration (read), indexing status (update), chunks and embeddings (read/write); no `CREATE` anywhere |
| realtime  | `REALTIME_DB_USER`   | Realtime session items                                      |
| sandbox   | `SANDBOX_DB_USER`    | Its own schema (`SANDBOX_DB_SCHEMA`), nothing in `public`   |
| crewdb_exporter | `epicstaff_monitoring` (fixed name) | One function, `monitoring.container_usage()`, and the counters every role may read; no table |

Two places set this up, each at the only moment it can be done safely:

1. **crewdb creates the roles** (`src/crewdb/custom-docker-entrypoint.sh`), as soon as the
   database accepts connections.
2. **django_app grants their table privileges** (`manage.py apply_service_grants`, run by
   `src/django_app/entrypoint.sh`) right after `migrate`.

Grants cannot run while migrations do: Postgres `GRANT` and `REVOKE` rewrite a table's catalog
row without locking the table, so one that meets a migration altering the same table fails
with `tuple concurrently updated`.

## crewdb: roles

`custom-docker-entrypoint.sh` wraps the pgvector entrypoint and starts a background setup
that:

1. Waits until the target database accepts connections.
2. Creates the django role (`create_django_user`), pins its `search_path` to `public` (the
   default, `"$user", public`, would search a schema named after the role first, so a table,
   function or operator there would shadow django_app's), and creates the `vector` extension:
   pgvector is not a trusted extension, so the django role could not. Trusted ones such
   as `pg_trgm` its migrations create themselves. `DJANGO_DB_USER` must differ from `DB_USER`.
   Then runs `ALTER EXTENSION vector UPDATE`, which brings a database created by an older image
   to the pgvector version the current image ships (see [Base image](#base-image)).
3. Moves every object in `public` a superuser owns to the django role
   (`transfer_public_objects_to_django_user`): tables (their indexes and owned sequences
   follow), other sequences, views, routines and types. Extension members stay. Earlier
   releases ran django_app as the superuser; on a database already moved this changes nothing.
   It does not move objects from an earlier django role: to rename `DJANGO_DB_USER`, run
   `REASSIGN OWNED BY <old> TO <new>; DROP ROLE <old>;` as `DB_USER` after crewdb created the new one.
4. Creates each other role if missing (`create_<service>_user`): `USAGE ON SCHEMA public`, and
   `ALTER DEFAULT PRIVILEGES ... REVOKE ALL ON TABLES` so a new table grants it nothing. The
   knowledge service runs no DDL, so its role may create nothing: earlier releases gave it
   `CREATEDB` and `CREATE` on `public` and the database, and crewdb revokes them and sets the
   role to `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS` on every start, so
   `KNOWLEDGE_DB_USER` must differ from `DB_USER`. Objects it already created are left in
   place (see [below](#objects-the-knowledge-role-owns)). The sandbox role owns its own schema
   and has it as its `search_path`.
5. Creates the role of the metrics exporter (`create_monitoring_user`, from
   `src/crewdb/monitoring_role.sql`): `epicstaff_monitoring`, with the password in
   `MONITORING_DB_PASSWORD`. It may call `monitoring.container_usage()`, which returns the CPU
   and memory of the container from its cgroup files, and nothing else. Reading a server file
   needs a superuser, so the function runs as its owner (`SECURITY DEFINER`) and reads those
   three files only. The role is not a member of `pg_monitor`, which would show it the queries
   of every other session. chatdb runs the same file as an init script.
6. Drops the legacy auto-grant event triggers (see below).
7. Touches `/tmp/users_created`, which the healthcheck (`custom-docker-entrypoint.sh
   healthcheck-users`) requires together with `pg_isready`.

Role, schema and database names are spliced into SQL, so they must be plain names (letters,
digits, `_`, `.`, `-`). Passwords are never spliced: psql reads them with `\getenv` and
`format()` quotes them. Every statement runs with `ON_ERROR_STOP=1`; any failure stops setup
with `[setup] ERROR` in the log before the flag is written, so crewdb never reports healthy
with a role missing.

### Objects the knowledge role owns

With `CREATE` rights the knowledge role could plant objects that other roles' sessions then run
with their own rights: an operator or function in `public` whose argument types match a query's
exactly (Postgres picks it over `pg_catalog`'s), a schema named after another role (first on the
default `"$user", public` search path), or a database. Revoking the rights stops new objects but
does not remove one that is already there, and crewdb neither drops nor reports them. The
knowledge service never creates objects, so after upgrading a volume from an earlier release,
treat anything the role owns as suspect.

To list them, connect to the crew database as `DB_USER` and run:

```sql
SELECT dependency.dbid, database.datname,
       pg_describe_object(dependency.classid, dependency.objid, dependency.objsubid) AS object
FROM pg_shdepend dependency
LEFT JOIN pg_database database ON database.oid = dependency.dbid
WHERE dependency.refclassid = 'pg_authid'::regclass
  AND dependency.refobjid = (SELECT oid FROM pg_roles WHERE rolname = '<knowledge>')
  AND dependency.deptype = 'o';
```

`object` is only described for rows in the current database (or `dbid` 0, a cluster-wide object
such as a database); for another database, connect to it and run the query there. After review,
remove what you did not create: `DROP OPERATOR public.= (varchar, varchar) CASCADE;`,
`DROP FUNCTION ... CASCADE;`, `DROP SCHEMA "<name>" CASCADE;`, `DROP DATABASE "<name>";`. If an
object is legitimate, hand it over instead: `REASSIGN OWNED BY <knowledge> TO <django>;` (once in
every database that has one).

### Legacy cleanup

Earlier releases installed the event triggers `auto_grant_on_create_table` and
`auto_grant_on_create_sequence` (functions `auto_grant_table_permissions()` and
`auto_grant_sequence_permissions()`) into the database. They live on the data volume, so an
image upgrade does not remove them, and they would keep granting privileges from a frozen copy
of the old matrix on every `CREATE TABLE`. crewdb drops them on every start, as the superuser
that created them. The cleanup is temporary: it can be deleted once every deployment has
started at least once on a release that contains it.

## Base image

crewdb is built on the official `pgvector/pgvector` image, pinned by version and digest in
`src/crewdb/Dockerfile.crewdb`: PostgreSQL 15 on Debian bookworm. Releases up to this change
used `ankane/pgvector:v0.5.1`, which is the same PostgreSQL major on the same Debian release
(glibc 2.36, ICU 72), so an existing `crew_pgdata` volume starts unchanged: no dump and restore,
no reindex, no collation version warning.

What an existing install sees on the first start of the new image:

- PostgreSQL moves from 15.4 to the image's 15.x minor; a minor upgrade needs nothing.
- The `vector` extension is updated in place (0.5.1 to the image's version) by the setup step
  above, before crewdb reports healthy, so django_app never runs against the old version.
  Existing vectors keep their values. The schema has no approximate (`ivfflat` or `hnsw`)
  index today, so there is nothing to rebuild: vector search is an exact ordering by distance.
  If an `hnsw` index is ever added, parallel index builds need the container's `--shm-size`
  (`shm_size` in compose) to be at least `maintenance_work_mem`, as pgvector's Docker notes say.
- Rolling crewdb back across a pgvector version is not supported: pgvector has no downgrade
  scripts, so the database keeps the newer extension version. An older image that still runs
  the update step stops at it with `extension "vector" has no update path from version "X" to
  version "Y"` (X the version in the volume, Y the older one the image ships): the setup runs
  psql with `ON_ERROR_STOP=1` under `set -e`, logs `setup stopped on the error above; crewdb will
  not report healthy`, never writes the healthcheck flag, so crewdb never reports healthy and
  django_app, which waits for a healthy crewdb, does not start. An image from before this
  change has no update step and starts, but SQL objects that only the newer library implements
  (the `halfvec` and `sparsevec` types, for one) fail with `could not find function ... in file
  vector.so`. Either way, restore the volume from a backup instead.

Changing the PostgreSQL major or the Debian release is a different upgrade: PostgreSQL refuses
to start on a data directory of another major (it needs `pg_upgrade` or a dump and restore),
and another glibc or ICU changes collation versions, so text indexes must be rebuilt. Keep the
`-pg15-bookworm` suffix of the tag when bumping pgvector.

## django_app: table grants

The grant matrix lives in one place, [`src/django_app/tables/service_db_grants.py`](../../src/django_app/tables/service_db_grants.py):
for each service, the env var holding its role name, the tables with their privileges (and
column-level `SELECT` or `UPDATE` where a role may read or change only some columns), and the
sequences.

`apply_service_grants` reads the role names from `MANAGER_DB_USER`, `KNOWLEDGE_DB_USER` and
`REALTIME_DB_USER`, checks that the roles exist, then for every table and sequence in the
matrix runs `REVOKE ALL` followed by the matrix's `GRANT`s. It runs:

- **in one transaction**, so a connected service never sees a table between its `REVOKE`
  and its `GRANT`, and a failure leaves the previous grants in place;
- **on every start**, so an existing database converges on the matrix whenever it changes;
- **strictly**: an unset role variable, a missing role, or a table or sequence that does not
  exist fails the command, and with it django_app's startup.

## Startup order

```
crewdb starts
  +--> postgres up --> roles created, ownership moved --> legacy triggers dropped --> flag --> healthy
                                                                               |
sandbox_new (depends_on crewdb healthy) ---------------------------------------+
  +--> piccolo migrations --> healthy                                          |
                               |                                               |
django_app (depends_on crewdb healthy, sandbox_new healthy) <------------------+
  +--> migrate --> apply_service_grants --> ... --> gunicorn --> healthy (/health)
                                                                   |
manager, knowledge_new, realtime (depends_on django_app healthy) <-+
```

The services that use the granted roles wait for django_app to be healthy, which it only
becomes after `apply_service_grants` has succeeded.

## Granting a service a new table

1. Add a `TableGrant` (and a `SequenceGrant` if the service inserts through a sequence it
   does not own) to the service's entry in `src/django_app/tables/service_db_grants.py`,
   with a comment saying why it needs that access.
2. The table must be created by a Django migration: the command fails if it does not exist.
3. Restart django_app. No crewdb rebuild is needed.

For a new restricted role, create it in `custom-docker-entrypoint.sh`, add a
`ServiceRoleGrants` to `SERVICE_ROLE_GRANTS`, and pass its role name variable to django_app
in `src/docker-compose.yaml`.

## Checking the roles

After changing `custom-docker-entrypoint.sh`, run `bash src/crewdb/tests/check_roles.sh`
(needs Docker). It builds the crewdb image and checks what the service roles may do: the
knowledge role can create no function, operator, schema or database and holds no superuser,
CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS; temporary tables and table grants still work;
the django role's `search_path` is `public`; setup refuses a knowledge role named after the
crewdb superuser; a restart of a volume from an older release takes the knowledge role's
rights back; and the monitoring role reads the container's CPU and memory and no server file,
table or other session's query. The `monitoring-checks` CI job runs it.
