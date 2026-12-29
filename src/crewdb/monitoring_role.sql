-- The role the metrics exporter of a PostgreSQL container signs in with (crewdb_exporter and
-- chatdb_exporter in src/docker-compose.yaml), and the one function it may call. Run by a
-- superuser: crewdb's custom-docker-entrypoint.sh on every start, chatdb as an init script on a
-- new data volume. Safe to run again.
--
-- The role gets no privilege but this function. It is not a member of pg_monitor, which would
-- show it the queries of every other session, with the data in them.
\set VERBOSITY terse
\getenv password MONITORING_DB_PASSWORD
-- A failing statement may carry the password: keep its text out of the server log.
SET log_min_error_statement = panic;
SET log_statement = 'none';
SELECT pg_catalog.format('CREATE USER epicstaff_monitoring WITH PASSWORD %L', :'password')
WHERE NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'epicstaff_monitoring')
\gexec

-- A role that may create schemas could have made this one first: the owner of a schema, or of
-- a function, can change what the function does.
CREATE SCHEMA IF NOT EXISTS monitoring;
ALTER SCHEMA monitoring OWNER TO CURRENT_USER;
GRANT USAGE ON SCHEMA monitoring TO epicstaff_monitoring;

-- CPU time, memory in use and memory limit of this container, from the cgroup files the kernel
-- shows it. Reading a server file needs a superuser, so the function runs as its owner and reads
-- these three files only. A file that is missing, or a limit of "max", gives NULL.
CREATE OR REPLACE FUNCTION monitoring.container_usage()
RETURNS TABLE (cpu_seconds double precision, memory_bytes bigint, memory_limit_bytes bigint)
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog
AS $$
    SELECT
        (regexp_match(pg_read_file('/sys/fs/cgroup/cpu.stat', 0, 4096, true), 'usage_usec (\d+)'))[1]::double precision
            / 1000000,
        (regexp_match(pg_read_file('/sys/fs/cgroup/memory.current', 0, 64, true), '^\d+'))[1]::bigint,
        (regexp_match(pg_read_file('/sys/fs/cgroup/memory.max', 0, 64, true), '^\d+'))[1]::bigint
$$;
ALTER FUNCTION monitoring.container_usage() OWNER TO CURRENT_USER;
REVOKE ALL ON FUNCTION monitoring.container_usage() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION monitoring.container_usage() TO epicstaff_monitoring;
