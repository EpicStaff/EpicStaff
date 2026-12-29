# Most surface copies one file may make for agents that use a surface another
# agent owns, by count and by summed JSON size. Each copy is a full Surface row,
# so without a bound a small file can write gigabytes. A file over either bound is rejected.
MAX_BORROWED_SURFACE_COPIES = 500
MAX_BORROWED_SURFACE_COPY_BYTES = 5 * 1024 * 1024

# Import-time only, never written to a file: the Surface entries an
# AgentDefinition entry owns, attached by nest_owned_surface_entries.
OWNED_SURFACE_ENTRIES_KEY = "owned_surface_entries"
