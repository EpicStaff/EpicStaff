# epicstaff_common

Shared helper code for sandbox Python tools (`src/shared/tools/*/main.py`).

Each tool ships as a standalone `main.py` uploaded to the sandbox — tools
can't import from the repo directly. This package is installed into every
tool's venv unconditionally (see `PREDEFINED_VENV_PACKAGES` in
`src/sandbox_new/manager/settings.py`), so shared code placed here is
available to import in any tool without duplicating it per tool.

Unlike `dotdict`, imports from this package are **not** auto-injected. Each
tool must write a real, explicit import statement, the same way tools already
import `epicstaff_storage`:

```python
from epicstaff_common import something
```

An explicit import is IDE-resolvable — auto-injected names (like `dotdict`)
show up as undefined to editors/linters.

Adding or changing code here requires no per-tool changes: the package is
already installed into every sandbox venv; tools opt in by importing what
they need.

## Config helpers

`resolve_setting(globals(), name, default)` / `require_setting(globals(), name)`
read a tool's `args_schema.json` `user_input` config field, falling back to
`default` (or raising `RuntimeError`) only on `None` or an empty string -- the sandbox
seeds these fields as module-level globals, and an unfilled, non-required
field arrives as an explicit `None`, not a missing key, so `False`/`0` must
stay real values (`require_setting` still refuses them). Pass `globals()` explicitly rather than relying on frame
inspection -- an extra token, no magic, IDE-resolvable.

`safe_error_message(error)` returns `str(error)` for a `RuntimeError` the
tool raised itself (hand-written, no secrets), or just `type(error).__name__`
for anything else -- never `str()` a third-party exception, which can echo a
query, a connection string, or a key.

## Office helpers

`epicstaff_common.office` holds what the Word and Excel tools share: the
`office_tool` decorator for `main` (returns an `OfficeToolError` as text, limits the
process to 700 MB of memory and 60 s of CPU time, and keeps library warnings off stderr, which the agent
reads as a failed call), storage with
the size limits (`OfficeStorage`), finding and replacing text across Word runs,
`{{name}}` placeholders, cell conversion, and `EditableWorkbook`, which refuses to
save a workbook when `openpyxl` would drop content from it.

It imports `python-docx` and `openpyxl` inside functions, because most sandbox
venvs have neither. A tool that uses it pins them in its own `requirements.txt`.

`epicstaff_common.markdown_tokens` parses the Markdown of the Word and Writer write
tools, and decides which link addresses are safe. It needs `markdown-it-py`.

## LibreOffice helpers

`epicstaff_common.opendocument` holds what the LibreOffice tools share, on top of the
limits, storage and placeholders in `office`. It needs `lxml`, also imported inside
functions.

- `Package` is the file, a zip of parts. `root(name)` returns the XML of a part. After a
  change call `mark_changed(element)`: only marked parts are written anew, all others are
  copied byte for byte. `open_package` refuses a signed file unless it is opened
  `for_reading`.
- `require_style` adds a named style that the file lacks, `automatic_style` adds one for a
  single use under a name the file doesn't have.
- `text_pieces`, `edit_paragraph` and `store_text` read and change the text of a Writer
  paragraph. White space in the XML is collapsed, and tabs, line breaks and extra spaces are
  elements, so never change `element.text` directly.

For Calc, `opendocument_cells` finds and changes cells without expanding repeated rows, and
`calc_formulas` turns a typed formula such as `=SUM(A1,B1)` into the stored
`of:=SUM([.A1];[.B1])` and back. `spreadsheet` holds what the Excel and Calc tools share:
cell ranges, the table in the answer and the checks that refuse a write (formulas without
the flag, an unknown sheet, replaced cells).

