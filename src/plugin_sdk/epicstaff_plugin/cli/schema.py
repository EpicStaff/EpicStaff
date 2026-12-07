"""`epicstaff-plugin schema`: write the manifest JSON Schema."""

import json
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.output import Output, UsageError
from epicstaff_plugin.contracts.manifest import render_manifest_json_schema


def schema(output_path: Path, output: Output) -> dict[str, Any]:
    """Write the schema; where, and the schema itself, the `data` of `--json`.

    Raises:
        UsageError: The file cannot be written.
    """
    text = render_manifest_json_schema()
    try:
        output_path.write_text(text, encoding="utf-8")
    except OSError as error:
        raise UsageError(f"cannot write {output_path}: {error}") from None
    output.line(f"wrote {output_path}")
    return {"path": str(output_path), "schema": json.loads(text)}
