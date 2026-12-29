"""Check that the Redis streams panel watches every stream with a fixed name.

Run from the repo root: ``python3 src/monitoring/tests/check_streams.py``. Fails when a stream
constant of src/shared/redis_streams, or the default of AGENT_REQUEST_STREAM in src/env.yaml,
is missing from src/monitoring/redis_exporter/streams.lua: its length and lag would then never
reach the Messaging chart of the EpicStaff overview dashboard, with no error anywhere.
"""

import re
import sys
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[2]
STREAMS_SCRIPT = SOURCE_ROOT / "monitoring" / "redis_exporter" / "streams.lua"
STREAM_CONSTANT = re.compile(r'^[A-Z_]+_STREAM = "([^"]+)"$', re.MULTILINE)
AGENT_REQUEST_STREAM_DEFAULT = re.compile(
    r'^ {6}AGENT_REQUEST_STREAM:\n(?: {8}.*\n)*? {8}default: "([^"]+)"$', re.MULTILINE
)
WATCHED_STREAM = re.compile(r"^  '([^']+)',$", re.MULTILINE)


def fixed_streams() -> set[str]:
    names = {
        name
        for module in (SOURCE_ROOT / "shared" / "redis_streams").glob("*.py")
        for name in STREAM_CONSTANT.findall(module.read_text(encoding="utf-8"))
    }
    agent_request_stream = AGENT_REQUEST_STREAM_DEFAULT.search(
        (SOURCE_ROOT / "env.yaml").read_text(encoding="utf-8")
    )
    if agent_request_stream is None:
        sys.exit("FAIL - no default of AGENT_REQUEST_STREAM found in src/env.yaml")
    return names | {agent_request_stream.group(1)}


def main() -> int:
    watched = set(WATCHED_STREAM.findall(STREAMS_SCRIPT.read_text(encoding="utf-8")))
    missing = sorted(fixed_streams() - watched)
    for name in missing:
        print(f"FAIL - {STREAMS_SCRIPT.name} does not watch the stream {name}", file=sys.stderr)
    if not missing:
        print(f"ok - {STREAMS_SCRIPT.name} watches {len(watched)} streams")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
