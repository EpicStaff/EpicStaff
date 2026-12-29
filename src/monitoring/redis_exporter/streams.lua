-- Run by redis_exporter (src/docker-compose.yaml) on every scrape, for the Messaging chart of
-- the EpicStaff overview dashboard. Returns pairs of a name and a number, which the exporter
-- reports as redis_script_values{key="<name>"}:
--
--   length:<stream>          entries the stream holds
--   lag:<stream>:<group>     entries the consumer group has not been given yet
--   read:<stream>:<group>    entries the consumer group has been given since the stream began
--
-- XLEN and XINFO GROUPS only: they show how much waits, never what a message says. The
-- exporter's own stream metrics use XINFO STREAM, which returns the first and the last entry,
-- so its Redis user is not allowed that command (the redis command in src/docker-compose.yaml).
--
-- The streams with a fixed name: the constants of src/shared/redis_streams and the default
-- of AGENT_REQUEST_STREAM (src/monitoring/tests/check_streams.py compares the lists). The
-- per-run result streams of the agent are not here: there is one for every run. A stream
-- that does not exist yet has length 0.
local streams = {
  'graph.messages',
  'agent.requests',
  'approval.requests_due',
  'dashboard.build_requests',
  'plugin_market.sync_requests',
  'recycle_bin.purge_requests',
  'transfer_jobs.requests',
  'transfer_jobs.light_requests',
}

local values = {}
for _, stream in ipairs(streams) do
  table.insert(values, 'length:' .. stream)
  table.insert(values, tostring(redis.call('XLEN', stream)))
  -- An error reply (no such stream) is a table with an err field and no entries.
  local groups = redis.pcall('XINFO', 'GROUPS', stream)
  if not groups.err then
    for _, group in ipairs(groups) do
      local fields = {}
      for index = 1, #group, 2 do
        fields[group[index]] = group[index + 1]
      end
      -- Redis leaves the lag and the read count out when it cannot tell them (entries
      -- deleted mid-stream).
      if fields['lag'] then
        table.insert(values, 'lag:' .. stream .. ':' .. fields['name'])
        table.insert(values, tostring(fields['lag']))
      end
      if fields['entries-read'] then
        table.insert(values, 'read:' .. stream .. ':' .. fields['name'])
        table.insert(values, tostring(fields['entries-read']))
      end
    end
  end
end
return values
