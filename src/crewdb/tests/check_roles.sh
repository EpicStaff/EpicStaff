#!/usr/bin/env bash
# Builds the crewdb image from src/crewdb and checks, on a container of its own, what the service
# roles that custom-docker-entrypoint.sh sets up may do in the database:
#
#   1. fresh volume, once setup has written its flag: the knowledge role cannot create a function
#      or an operator in public, a schema or a database, and can still create a temp table; the
#      knowledge role is neither superuser nor CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS;
#      the django role's search_path is public alone;
#   2. table grants still work: a table the django role creates in public and grants the knowledge
#      role SELECT and UPDATE on, as apply_service_grants does, the knowledge role can read and
#      update;
#   3. upgrade path: on a volume where the knowledge role still holds the rights older releases
#      gave it (CREATEDB, CREATE on public and on the database) and has used them to plant an
#      operator in public and a schema named after the django role, a restart takes the rights
#      away and drops none of the planted objects;
#   4. the monitoring role, after that restart (so setup has created it twice): it reads the
#      container's CPU and memory through monitoring.container_usage() and the counters every
#      role may read, and nothing else: no server file, no table, no other session's queries,
#      and it cannot replace the function it calls;
#   5. a knowledge role named after the crewdb superuser: on the same volume, setup logs a
#      "[knowledge] ERROR" line, never writes its flag, and leaves the superuser a superuser.
#
# Needs Docker. Everything it creates is named crewdb-roles-check-<pid> and removed on exit; the
# credentials are throwaway values, and every connection goes over the container's local socket.
#
# Usage: bash src/crewdb/tests/check_roles.sh
set -euo pipefail

# Git Bash on Windows would otherwise rewrite the container paths passed to docker exec.
export MSYS_NO_PATHCONV=1

crewdb_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
name="crewdb-roles-check-$$"
image="$name:latest"
container="$name"
volume="$name-data"
same_user_container="$name-same-user"

superuser=roles_check_super
database=crew
django_role=django_app
manager_role=manager_role
knowledge_role=knowledge_role
realtime_role=realtime_role
# The name monitoring_role.sql gives it.
monitoring_role=epicstaff_monitoring

failures=0
pass() { echo "ok - $1"; }
fail() {
  echo "not ok - $1"
  failures=$((failures + 1))
}

cleanup() {
  docker rm -f "$name" "$same_user_container" > /dev/null 2>&1 || true
  docker volume rm "$volume" > /dev/null 2>&1 || true
  docker image rm "$image" > /dev/null 2>&1 || true
}
trap cleanup EXIT

# sql ROLE STATEMENT: runs STATEMENT as ROLE; prints the result unaligned, errors to stderr.
sql() {
  docker exec -i "$container" psql -X -q -At -v ON_ERROR_STOP=1 -U "$1" -d "$database" -c "$2"
}

# expect_denied LABEL ROLE STATEMENT: ROLE gets "permission denied" for STATEMENT. Any other
# error (a typo, a missing object) fails the check, so it cannot pass by accident.
expect_denied() {
  local output
  if output=$(sql "$2" "$3" 2>&1); then
    fail "$1 (it succeeded)"
  elif grep -q 'permission denied' <<< "$output"; then
    pass "$1"
  else
    fail "$1 (failed, but not on a permission: $output)"
  fi
}

# expect_allowed LABEL ROLE STATEMENT
expect_allowed() {
  local output
  if output=$(sql "$2" "$3" 2>&1); then
    pass "$1"
  else
    fail "$1 ($output)"
  fi
}

# expect_equal LABEL ACTUAL EXPECTED
expect_equal() {
  if [ "$2" = "$3" ]; then
    pass "$1"
  else
    fail "$1 (got '$2', expected '$3')"
  fi
}

# wait_for_setup FIRST_LOG_LINE: waits up to 120 s for the flag custom-docker-entrypoint.sh
# writes once setup is done, and returns 1 at once if the log from FIRST_LOG_LINE on says setup
# stopped on an error. The caller removes a stale flag first: /tmp survives a restart.
wait_for_setup() {
  local attempt
  for attempt in $(seq 1 60); do
    if docker exec "$container" test -f /tmp/users_created 2> /dev/null; then
      return 0
    fi
    if docker logs "$container" 2>&1 | tail -n +"$1" | grep -Fq '[setup] ERROR: setup stopped'; then
      return 1
    fi
    sleep 2
  done
  return 1
}

# require_setup FIRST_LOG_LINE: wait_for_setup, or ends the check with the container's log.
require_setup() {
  if ! wait_for_setup "$1"; then
    echo "Bail out! crewdb setup did not finish; its log:" >&2
    docker logs --tail 60 "$container" >&2 || true
    exit 1
  fi
}

log_line_count() { docker logs "$container" 2>&1 | wc -l; }

# role_attributes ROLE: superuser, createdb, createrole, replication, bypassrls, as t/f.
role_attributes() {
  sql "$superuser" "SELECT concat_ws(',', rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls)
                    FROM pg_roles WHERE rolname = '$1'"
}

echo "# building the crewdb image"
(cd "$crewdb_dir" && docker build -q -f Dockerfile.crewdb -t "$image" .) > /dev/null

docker volume create "$volume" > /dev/null
docker run -d --name "$container" -v "$volume:/var/lib/postgresql/data" \
  -e POSTGRES_USER="$superuser" -e POSTGRES_PASSWORD=throwaway-super -e POSTGRES_DB="$database" \
  -e POSTGRES_PORT=5432 -e PGDATA=/var/lib/postgresql/data/pgdata \
  -e DJANGO_DB_USER="$django_role" -e DJANGO_DB_PASSWORD=throwaway-django \
  -e MANAGER_DB_USER="$manager_role" -e MANAGER_DB_PASSWORD=throwaway-manager \
  -e KNOWLEDGE_DB_USER="$knowledge_role" -e KNOWLEDGE_DB_PASSWORD=throwaway-knowledge \
  -e REALTIME_DB_USER="$realtime_role" -e REALTIME_DB_PASSWORD=throwaway-realtime \
  -e SANDBOX_DB_USER=sandbox_role -e SANDBOX_DB_PASSWORD=throwaway-sandbox -e SANDBOX_DB_SCHEMA=sandbox \
  -e MONITORING_DB_PASSWORD=throwawaymonitoring \
  "$image" postgres -c port=5432 > /dev/null
if ! wait_for_setup 1; then
  # On a fresh volume setup can reach the server initdb runs before it shuts it down, and then
  # stops on "the database system is shutting down" (a race in custom-docker-entrypoint.sh, not
  # what this check is about). The roles are then created on the next start, as on any restart.
  echo "# note: setup did not finish on the first start; restarting once"
  first_log_line=$(($(log_line_count) + 1))
  docker exec "$container" rm -f /tmp/users_created
  docker restart "$container" > /dev/null
  require_setup "$first_log_line"
fi

echo "# 1. fresh volume"
expect_denied "knowledge cannot create a function in public" "$knowledge_role" \
  'CREATE FUNCTION public.check_function() RETURNS integer LANGUAGE sql AS $$SELECT 1$$'
expect_denied "knowledge cannot create an operator in public" "$knowledge_role" \
  'CREATE OPERATOR public.=== (LEFTARG = text, RIGHTARG = text, FUNCTION = pg_catalog.texteq)'
expect_denied "knowledge cannot create a schema" "$knowledge_role" 'CREATE SCHEMA check_schema'
expect_denied "knowledge cannot create a database" "$knowledge_role" 'CREATE DATABASE check_database'
expect_allowed "knowledge can still create a temp table" "$knowledge_role" 'CREATE TEMP TABLE check_temp (id integer)'
expect_equal "knowledge is not superuser, createdb, createrole, replication or bypassrls" \
  "$(role_attributes "$knowledge_role")" "f,f,f,f,f"
expect_equal "the django role's search_path is public alone" "$(sql "$django_role" 'SHOW search_path')" "public"

echo "# 2. table grants"
sql "$django_role" "CREATE TABLE public.grants_check (id integer PRIMARY KEY, name text);
                    INSERT INTO public.grants_check VALUES (1, 'before');
                    GRANT SELECT, UPDATE ON public.grants_check TO \"$knowledge_role\""
expect_allowed "knowledge can update a table it was granted UPDATE on" "$knowledge_role" \
  "UPDATE public.grants_check SET name = 'after' WHERE id = 1"
expect_equal "knowledge can read a table it was granted SELECT on" \
  "$(sql "$knowledge_role" 'SELECT name FROM public.grants_check WHERE id = 1' 2>&1)" "after"

echo "# 3. upgrade path"
# The rights older releases gave the knowledge role, and what it could plant with them.
sql "$superuser" "ALTER ROLE \"$knowledge_role\" CREATEDB;
                  GRANT CREATE ON SCHEMA public TO \"$knowledge_role\";
                  GRANT CREATE ON DATABASE \"$database\" TO \"$knowledge_role\""
sql "$knowledge_role" "CREATE FUNCTION public.planted_eq(varchar, varchar) RETURNS boolean
                         LANGUAGE sql AS \$\$SELECT \$1::text = \$2::text\$\$;
                       CREATE OPERATOR public.= (LEFTARG = varchar, RIGHTARG = varchar, FUNCTION = public.planted_eq);
                       CREATE SCHEMA \"$django_role\""

first_log_line=$(($(log_line_count) + 1))
docker exec "$container" rm -f /tmp/users_created
docker restart "$container" > /dev/null
require_setup "$first_log_line"

expect_equal "after a restart knowledge is not createdb" "$(role_attributes "$knowledge_role")" "f,f,f,f,f"
expect_denied "after a restart knowledge cannot create a function in public" "$knowledge_role" \
  'CREATE FUNCTION public.check_function_after_restart() RETURNS integer LANGUAGE sql AS $$SELECT 1$$'
expect_denied "after a restart knowledge cannot create a schema" "$knowledge_role" 'CREATE SCHEMA check_schema_after_restart'
expect_denied "after a restart knowledge cannot create a database" "$knowledge_role" 'CREATE DATABASE check_database_after_restart'

expect_equal "the restart drops none of the planted objects" \
  "$(sql "$superuser" "SELECT (SELECT count(*) FROM pg_operator WHERE oprname = '=' AND oprnamespace = 'public'::regnamespace
                                AND oprleft = 'varchar'::regtype AND oprright = 'varchar'::regtype)
                       + (SELECT count(*) FROM pg_namespace WHERE nspname = '$django_role')")" "2"

echo "# 4. monitoring role"
expect_equal "monitoring reads the container's CPU and memory" \
  "$(sql "$monitoring_role" 'SELECT cpu_seconds > 0 AND memory_bytes > 0 FROM monitoring.container_usage()' 2>&1)" "t"
expect_allowed "monitoring reads the counters every role may read" "$monitoring_role" \
  'SELECT sum(numbackends), sum(xact_commit) FROM pg_stat_database'
expect_denied "monitoring cannot read a server file" "$monitoring_role" \
  "SELECT pg_read_file('/etc/passwd')"
expect_denied "monitoring cannot read a table" "$monitoring_role" 'SELECT name FROM public.grants_check'
expect_denied "monitoring cannot replace the function it calls" "$monitoring_role" \
  'CREATE OR REPLACE FUNCTION monitoring.container_usage()
     RETURNS TABLE (cpu_seconds double precision, memory_bytes bigint, memory_limit_bytes bigint)
     LANGUAGE sql AS $$SELECT 0::double precision, 0::bigint, 0::bigint$$'
expect_equal "monitoring is not superuser, createdb, createrole, replication or bypassrls" \
  "$(role_attributes "$monitoring_role")" "f,f,f,f,f"
expect_equal "monitoring cannot see other sessions' queries" \
  "$(sql "$superuser" "SELECT pg_has_role('$monitoring_role', 'pg_read_all_stats', 'MEMBER')")" "f"
expect_equal "no other role may call monitoring.container_usage()" \
  "$(sql "$superuser" "SELECT has_function_privilege('$knowledge_role', 'monitoring.container_usage()', 'EXECUTE')")" "f"

echo "# 5. knowledge role named after the superuser"
# The same volume, so the superuser already exists and only the knowledge role's name differs.
docker stop "$container" > /dev/null
container="$same_user_container"
docker run -d --name "$container" -v "$volume:/var/lib/postgresql/data" \
  -e POSTGRES_USER="$superuser" -e POSTGRES_PASSWORD=throwaway-super -e POSTGRES_DB="$database" \
  -e POSTGRES_PORT=5432 -e PGDATA=/var/lib/postgresql/data/pgdata \
  -e DJANGO_DB_USER="$django_role" -e DJANGO_DB_PASSWORD=throwaway-django \
  -e KNOWLEDGE_DB_USER="$superuser" -e KNOWLEDGE_DB_PASSWORD=throwaway-knowledge \
  "$image" postgres -c port=5432 > /dev/null
setup_outcome=timeout
for attempt in $(seq 1 60); do
  if docker exec "$container" test -f /tmp/users_created 2> /dev/null; then
    setup_outcome=finished
    break
  fi
  if docker logs "$container" 2>&1 | grep -Fq '[setup] ERROR: setup stopped'; then
    setup_outcome=stopped
    break
  fi
  sleep 2
done
expect_equal "setup stops and never writes its flag" "$setup_outcome" "stopped"
if docker logs "$container" 2>&1 | grep -Fq '[knowledge] ERROR'; then
  pass "setup logs a [knowledge] ERROR line"
else
  fail "setup logs a [knowledge] ERROR line"
fi
expect_equal "the superuser is still a superuser" \
  "$(sql "$superuser" "SELECT rolsuper FROM pg_roles WHERE rolname = '$superuser'" 2>&1)" "t"

if [ "$failures" -gt 0 ]; then
  echo "FAILED: $failures check(s)"
  exit 1
fi
echo "PASSED"
