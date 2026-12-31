# Classification Decision Table Node

A graph node type that evaluates tabular decision logic with Python expressions, LLM prompts, and pre/post computation hooks. Extends the simpler `DecisionTableNode` with multi-column conditions, continue/stop flow control, field-level expressions and manipulations, and per-row routing.

**Source files:**
- Backend engine: `src/crew/services/graph/subgraphs/classification_decision_table_node.py`
- Django model: `src/django_app/tables/models/graph_models.py` (`ClassificationDecisionTableNode`, `ClassificationConditionGroup`, `ClassificationDecisionTablePrompt`)
- Crew runtime data model: `src/shared/models/graph_nodes.py` (`ClassificationDecisionTableNodeData`, `ClassificationConditionGroupData`, `PromptConfigData`)
- Graph builder / routing: `src/crew/services/graph/graph_builder.py` (`add_classification_decision_table_node`)

## How It Works

A CDT node runs as a LangGraph subgraph with two internal steps:

```
START → enter (pre-computation) → evaluate (rows + post-computation) → END
```

1. **Pre-computation** (`enter` node) — runs sandboxed Python (`main()`) to prepare variables before table evaluation. On error → `result_node = next_error_node or END` and row evaluation is skipped.
2. **Row evaluation** (`evaluate` node) — condition groups are evaluated top-to-bottom by `order`. Each row has field expressions (AND-combined), an optional main expression, an optional LLM prompt, manipulation code, an optional `next_node` (routing target), and a continue flag.
3. **Post-computation** — runs after routing is decided. Does not influence routing (except: on error → `next_error_node`/`END`).
4. **Routing** — the parent graph reads the CDT's `result_node` from `system_variables` and routes there; falls back to `default_next_node`. See **Routing** below.

## Node Configuration

`ClassificationDecisionTableNodeData` (`src/shared/models/graph_nodes.py`):

```python
class ClassificationDecisionTableNodeData(BaseModel):
    node_name: str
    pre_python_code: PythonCodeData | None = None  # sandboxed code w/ main()
    pre_input_map: dict[str, str] = {}  # "local_name": "variables.path"
    pre_output_variable_path: str | None = None  # where to store main() return
    post_python_code: PythonCodeData | None = None  # same pattern as pre
    post_input_map: dict[str, str] = {}
    post_output_variable_path: str | None = None
    condition_groups: list[ClassificationConditionGroupData] = []
    prompts: dict[str, PromptConfigData] = {}  # prompt library keyed by id
    default_next_node: str | None = None
    next_error_node: str | None = None
    fallback_llm_config_id: int | None = None
    fallback_llm: LLMData | None = None  # answers a prompt whose own LLM failed
    fallback_llm_warning: str | None = None  # set when the fallback was dropped
```

> Note: there is no `route_variable_name`, `route_map`, or `expression_errors_as_false` — those were removed (migrations 0172/0174). Routing is purely `next_node`-based (below).

## Condition Groups (Rows)

`ClassificationConditionGroupData` (`src/shared/models/graph_nodes.py`):

```python
class ClassificationConditionGroupData(BaseModel):
    group_name: str
    expression: str | None = None  # main Python expression (optional)
    prompt_id: str | None = None  # reference into node `prompts`
    manipulation: str | None = None  # main Python manipulation code
    continue_flag: bool = False  # after a MATCH: True=continue, False=stop
    next_node: str | None = None  # routing target (resolved node name)
    dock_visible: bool = True  # enabled flag (see below)
    order: int = 0  # evaluation order
    field_expressions: dict[str, str] = {}  # column → expression fragment
    field_manipulations: dict[str, str] = {}  # column → assignment expression
```

### Field Expression Formats

Field expressions are AND-combined, then the main `expression` is AND-appended. Format options:
- **Bare value**: `"start"` → `field == "start"`
- **Operator prefix**: `> 5`, `!= "end"`, `in ("a", "b")` → `field > 5`
- **Full expression**: `field > 0 and field < 10` → used as-is

Empty/None expressions evaluate as `True` — a row with only field_expressions matches if those pass; a row with no expressions at all always matches.

### Evaluation Flow Per Row

1. Build the combined expression (`field_expressions` AND-joined, then `expression`).
2. Evaluate it in the sandbox. **False ⇒ skip the row entirely** (no prompt, no manipulation, no routing capture).
3. **Match (True):**
   - Execute the LLM prompt if `prompt_id` is set.
   - Execute the combined manipulation (`field_manipulations` + `manipulation`); changes are written back to state.
   - If `next_node` is set → take it as the routing target and **stop**. `continue_flag` is not consulted at all.
   - Otherwise, if `continue_flag` is `False` → **stop**. If `True` → continue to the next row.

Two consequences of that order, both easy to get wrong:

- **An explicit route is terminal.** A matched row with a non-null `next_node` ends evaluation even with `continue_flag = True` — the flag is only reached on rows that capture no target. Covered by the `explicit-route-is-terminal-even-with-continue` case of `test_routing`.
- **`continue_flag` is consulted only after a row matches.** A non-matching row always falls through to the next row regardless of the flag.

### Routing

There is **no** route-code/route-map lookup. Each matched row's `next_node` (a resolved graph node-name string, derived from `next_node_id` by the Django→pydantic converter) is the routing target.

Priority after all rows are evaluated:

```
first matched row's next_node  >  default_next_node  >  END
errors (pre-comp / expression / manipulation / prompt / post-comp)  ⇒  next_error_node  >  END
```

The **first** matching row with a non-null `next_node` wins, and evaluation stops there — no later row can overwrite it, because there is no later row. `matched_next_node` is assigned exactly once, immediately followed by `break`
(`classification_decision_table_node.py`, "Step 4: An explicit route is terminal"). The engine sets
`system_variables[node]["result_node"]`, and `add_classification_decision_table_node` (graph_builder.py) returns `result_node or default_next_node`.

So `continue_flag = True` only keeps evaluation going across rows that match **without** capturing a target — an enrichment row that writes variables and hands over to the next rule.

> `route_code` exists on the Django model but is a **frontend-only** identifier (the canvas output-port id). It is not in the runtime pydantic model and the engine never reads it. A row can therefore carry a `route_code` and still have a null `next_node` — nothing is connected to that output port on the canvas — and such a row does **not** end evaluation: it falls through to the `continue_flag` check like any unrouted row.

### Enabled / disabled rows (`dock_visible`)

`dock_visible=False` means the row is **disabled**: `build()` filters those groups out before evaluation, so a disabled row is never evaluated and its prompt/manipulation never run. (On the frontend it also hides the row's output port.)

## Pre/Post Computation

`pre_python_code` / `post_python_code` are `PythonCodeData` objects (`code`, `entrypoint`, `venv_id`, …). They run in the **same sandbox** as expressions/manipulations via `RunPythonCodeService` (not in-process `exec()`):

1. The input map is resolved into kwargs and passed to the entrypoint (`main`).
2. The return value is stored via `set_output_variables` at `output_variable_path`.

### Input Map Path Resolution

The pre-computation, post-computation and decision model input maps are read with the same grammar as a regular node's input map (`src/crew/utils/map_variables.py`: `split_default`, `walk_state_path`, `to_plain_data`), through `_resolve_input_map` / `_read_state_path`. Bracket rules live in `src/shared/state_path.py` (`dynamic_key_path_refusal`), which crew applies at run time and Django on save and import. No `eval()` is used.

- **Roots.** A path starts at `variables`, `system_variables`, `session_id` or `node_name`. (A regular node accepts only `variables`.) The root is always written by name, never read from a dynamic key: `[variables.k]` or `.[variables.k]` is refused, because the value of `variables.k` would pick a whole root such as `variables` or `system_variables`.
- **Segments.** Dot access (`variables.chat_id`) and list indices (`variables.messages[0]`). No segment may start with `_`. An entry must name a path: `''` or `'|null'` is refused, default or not, because a path with no segment would read the whole state.
- **Dynamic keys.** A bracket holding a path, such as `variables.inboxes[variables.chat_id].messages`, reads that path first and uses its value as the key or index. The `_` rule applies to its segments too; the value itself may start with `_`, because it is looked up as a key, never as an attribute. A bracket holds either list index digits or one dotted path of word segments. Anything else is refused rather than read some other way: nested brackets (`m[a[b]]`, `m[variables.ids[0]]`), a sign (`m[-1]`), or a default inside the bracket (`m[variables.i|0]`; the default starts at the first `|`, so it leaves the bracket open).
- **Defaults.** `path|default` is used when a name in the path is not found, or when a dynamic key is not a key of the mapping it reads (`variables.inboxes[variables.chat_id].messages|null` on the first message of a chat that has no entry yet): `|null` / `|none` give `None`, `|true` / `|false` a bool (any letter case), digits an int (`|0`), anything else the text itself (`|-1` is the text `"-1"`). A path that is found keeps its value, even `None`. A default does not cover a list index the list does not have, whether written (`messages[5]`) or read from a dynamic key; a regular node fails on a missing list index too.
- **Values.** The value is passed as plain JSON data. A path that reads a built-in method (`variables.update`, `variables.name.upper`) is refused.

**Failures.** An entry without a path, a path that is not found and has no default, a missing list index, a `_` segment, an unsupported bracket and a path that reads a method all fail the table before the sandbox or decision model call. The table then routes to `next_error_node` (or END) with an error message that names the map, the entry and the path, never a value:

- `Pre-computation input map entry '<name>' has no variable path.`
- `Pre-computation input map entry '<name>': variable path '<path>' was not found and has no default (write '<path>|null' to allow a missing value).`
- `Post-computation input map entry '<name>': variable path '<path>' reads a list index that its value does not have.`
- `Prompt '<id>' input map entry '<name>': Variable path '<path>' is not allowed: path segments cannot start with '_'.` (a decision model entry)

A regular node is more lenient: a missing path without a default becomes `None` (or `"not found"` in an end node's output map) and only logs a warning.

Saving or importing a flow refuses, in any of these maps, an entry without a path, a path starting with a bracket, a `_` segment (dynamic key paths included) and an unsupported bracket (`src/django_app/tables/validators/run_refusal_validator.py`). The input map of an LLM prompt is not checked, because crew never reads it. Whether a path exists is only known at run time.

## Expressions and Manipulations (Sandboxed)

Row expressions and manipulations run in a sandboxed subprocess via `RunPythonCodeService`:

- State variables are serialized into the sandbox as a dict and exposed as a `SimpleNamespace` (`variables`) for dot access; referencing a variable that isn't present raises `AttributeError`.
- Expressions must return `bool`.
- Manipulations modify `variables`; changes are written back to state.

## LLM Prompts

Prompts live in the `prompts` dict on the node, keyed by id:

```python
class PromptConfigData(BaseModel):
    prompt_text: str  # template with {var_name} / {var[key]} placeholders
    llm_id: int | None = None
    output_schema: dict | str = {}  # JSON Schema for structured output
    result_variable: str = "prompt_result"  # state variable to store the result
    variable_mappings: dict[str, str] = {}  # extract fields: state_var → result_field
    llm_data: LLMData | None = None  # resolved at runtime
    kind: PromptKind = "llm"  # or "decision", see "Decision model entries"
    decision_config: DecisionConfigData | None = None  # decision entries only
    questions: dict[str, DecisionQuestion] = {}  # decision entries only
    input_map: dict[str, str] = {}  # decision entries only
```

An LLM prompt runs on its own `llm_config`, else on the node's Default LLM: the node's `default_llm_config`, or, while `use_default_llm_config` is on, the organization's current Classification Decision Table default (`DefaultModels.cdt_llm_config`). Django resolves it when the session is built (`ConverterService.convert_classification_decision_table_node_to_pydantic`), so `llm_id` is the id of the config that runs and changing the default changes the next run without saving the flow. A node on the default whose organization has none leaves the prompt without an LLM, which fails as before. Saving: a new node sent with neither `default_llm_config` nor `use_default_llm_config` uses the default when the flow's organization has one; `use_default_llm_config: true` without a default is a 400; sending both is a 400; a non-null `default_llm_config` turns the flag off and `use_default_llm_config: true` clears it.

When the call fails with a provider-side error (`FALLBACK_TRIGGERS` in `src/shared/llm_fallback_triggers.py`), it is made once more on the node's `fallback_llm_config`, if one is set.

The prompt is rendered by `src/shared/flow_templates.py` (the same rule applies to task and agent instructions and knowledge queries; its module docstring is the full rule). `{{` / `}}` are literal braces. Each placeholder becomes `str()` of a flow value:

- `{var_name}` is the variable of exactly that name (`{user-id}` works too).
- `{context[user_input]}` and `{context.user_input}` both read key `user_input` of the `context` value; `{items[0]}` reads an index of a list. Only plain JSON data is walked, by key or index; attributes are never read, because attribute access on a live value can reach the crew process environment.

Two kinds of placeholder fail the node before the LLM is called, with a public error that names the placeholder, and route the table to its error node: a path segment starting with `_` (`{context._x}`, `{data[__class__]}`), and a conversion such as `{topic!r}`. A prompt that names a value that does not exist (a missing variable, key or index) is sent as written, with nothing substituted. So is a prompt holding a positional placeholder (`{}`, `{0}`), a format spec (`{topic:>10}`), a JSON example such as `{"label": "x"}` — even next to real placeholders — or a lone brace; write example braces as `{{` and `}}`. The rendered prompt is sent via `litellm.acompletion`. When `output_schema` is non-empty it is applied as a `response_format` of `{"type": "json_schema", "json_schema": {"name": ..., "schema": <output_schema>, "strict": True}}` (DeepSeek gets `{"type": "json_object"}` and the schema in a system message); a string schema is JSON-parsed first. If `output_schema` is empty or invalid JSON, the request is sent without `response_format`. The response is parsed via `extract_first_json_object`, stored at `result_variable`, and `variable_mappings` extract individual fields into other state variables.

The JSON-LLM helper (`run_json_llm`, `extract_first_json_object`) lives in `src/shared/decision_models/json_llm.py`.

## Decision model entries

A decision model entry is a prompt with `kind: "decision"` and a `decision_config`: a decision model of the model catalog (TypeSafe, OpenAI, Gemini and others) or an LLM config. It asks up to 128 typed questions (`noul`, `choice`, `score`) about a JSON state and returns structured answers. Switching the provider changes only the config, not the table.

**Row pattern.** Row 1 runs the entry (`prompt_id` set, Continue on). Rows below route on the stored result: `<result_variable>.answers.<question>.noul|choice|score|confidence`, for example `company_check.answers.is_engineering.noul > 0.8`.

**Before the run.** A config that cannot work (no provider, model, required key or base URL, a config or its provider key in the recycle bin, a permanently deleted LLM config) or that the organization does not allow refuses the run with a 400 before the session is sent to crew. A model that is deprecated or left the catalog still runs.

**State sent.** The entry's input map becomes one JSON object, read as described in **Input Map Path Resolution**. A missing path fails the entry unless it has a default, such as `variables.region|null`. If every value is `None`, the entry fails before any call.

**Result.** Stored under the result variable as `{answers, provider, model_version}`.

**Errors** (reported as written here, then `next_error_node`):
- `Prompt "<id>" has no decision model config.`
- `Prompt "<id>" has no valid decision model questions.`
- `Prompt "<id>" has no input values.`
- `Prompt '<id>' input map entry '<name>': ...` — a path of the entry's input map cannot be read (see **Input Map Path Resolution**).
- `Prompt "<id>": <message>` when the call fails. The message comes from the adapter and never quotes the provider. The messages for catalog providers are in `src/shared/decision_models/litellm_adapter.py` (for example "The provider rejected the API key.", "The provider's rate limit was reached.", "The provider did not answer in time.").

**Cost.** The litellm cost, for catalog providers and for an LLM config. A model litellm has no price for costs 0.

**Run message.** The prompt message carries `provider` and `model_version`. `prompt_text` is the state sent, `raw_response` is the stored result JSON.

## Message Ordering

CDT messages (start, condition-group result, manipulation, prompt, finish) are tagged with a global monotonic `execution_order` (one value per CDT iteration), shared with all other nodes via `system_variables["execution_order"]`, so the session timeline orders correctly across loops and subflows.

## Export

A CDT node can be exported on its own as a background job, like every export. The `export_format` in the body selects what the job's `.zip` holds:

```
POST /api/classification-decision-table-node/export-jobs/   {"ids": [<node id>], "export_format": "json"}   # default
POST /api/classification-decision-table-node/export-jobs/   {"ids": [<node id>], "export_format": "csv"}
```

It answers `202 {"job_id"}`; poll `GET /api/transfer-jobs/{job_id}/` and download the archive once the job completes. A node outside the active organization is a `404 export_entities_not_found`.

### JSON (`export_format=json`, default)

Reuses the partial-export pipeline (`GraphPartialExportService`), so the file is structurally identical to a [partial node export](../import_export/PARTIAL_NODE_IMPORT_EXPORT.md) of a single CDT node — the node plus its transitive dependencies (LLM configs, prompts' configs, referenced Python code). The archive holds it as `export.json`. Because of this, the archive **is re-importable** into any existing graph via the graph `partial-import` endpoint, which returns the node unsaved for the flow editor to place on the canvas; it is persisted when the user saves the flow.

The archive's file name is prefixed `CDT_` (e.g. `CDT_my_node_2026-06-11.zip`).

A node on "Use Default" (`use_default_llm_config`) is exported with the flow organization's current CDT default as a dependency, named by `source_default_llm_config`; the same holds for a node in a full flow export or a copy-paste. On import the node keeps the flag when the target organization has a CDT default, and otherwise takes the carried config as its own `default_llm_config` with the flag off. A carried config that nothing in the resolved file uses is dropped before the import, so it is not created and needs no `llm_configs:CREATE`. A file without that key keeps the flag, and the node runs without a Default LLM until the organization sets a default. See *"Use Default" across organizations* in the [import/export doc](../import_export/IMPORT_EXPORT_SYSTEM_DOCUMENTATION.md#organization-scoping).

### CSV (`export_format=csv`)

Produced by `export_condition_groups_csv()` in `tables/import_export/export_tabular_projections/export_classification_decision_table_csv.py`. The archive holds it as `CDT_<node name>_<date>.csv`. This is a **read-only, human-readable report** — it flattens the node's rules into a spreadsheet and **cannot be re-imported**. Use it for review, sharing, or auditing decision logic outside the app.

The file is laid out as several labelled sections:

| Section | Contents |
|---|---|
| `CLASSIFICATION DECISION TABLE` | Node-level summary: node name, default AI model, fallback AI model, whether pre/post scripts exist, default next step, on-error step, rule count |
| `AI MODELS USED` | One row per distinct LLM config the node or its rows run on, including the organization default a node on "Use Default" runs on and the fallback — columns: Configuration Name, Model, Temperature, Max Tokens |
| `DECISION RULES` | One row per condition group |

Each rule row in the `DECISION RULES` section has these columns:

```
#, Rule Name, Section, Route Code, Condition, AI Prompt, AI Model,
Saves Result To, Action, Field Conditions, Field Actions,
Continue After Match, Next Step
```

Notes on formatting:
- `Default AI Model` names a pinned config as `<config name> (<model>)`, or just the config name when the two match. A node on "Use Default" shows the flow organization's current Classification Decision Table default as the editor does, `Use Default · <model> (<config name>)`, or `Use Default (none set)` while the organization has none. The default is read when the CSV is built, so a later change of the default is not reflected in an exported file.
- A rule whose LLM prompt has no own config shows the `Default AI Model` value in its `AI Model` column, since the prompt runs on the table's Default LLM.
- Field-level mappings (`Field Conditions`, `Field Actions`) are rendered as newline-joined `key: value` pairs within a single cell.
- Node references (`Next Step`, and the node-level next/error steps) are resolved to the target node's label (`<name> #<number>`), falling back to `node #<id>` when the name is unavailable.
- `Continue After Match` is rendered as `Yes` / `No`.

## DB Schema

```
ClassificationDecisionTableNode
├── graph (FK → Graph)
├── node_name (free-form label; may repeat within the graph)
├── node_number (#N badge, assigned by the server)
├── pre_python_code, post_python_code (FK → PythonCode)
├── pre_input_map, pre_output_variable_path
├── post_input_map, post_output_variable_path
├── default_next_node_id, next_error_node_id, default_llm_config
├── fallback_llm_config      # retried once when a prompt's own LLM fails
├── use_default_llm_config  # Default LLM = the org's current CDT default; never with default_llm_config
├── condition_groups → ClassificationConditionGroup[]
│   ├── group_name, order
│   ├── expression, field_expressions (JSON)
│   ├── prompt (FK → ClassificationDecisionTablePrompt)
│   ├── manipulation, field_manipulations (JSON)
│   ├── continue_flag
│   ├── next_node_id        # routing target (the field the engine uses)
│   ├── dock_visible        # enabled/disabled
│   ├── route_code          # frontend port id (unused at runtime)
│   └── section             # FK → ClassificationConditionGroupSection, visual grouping
└── prompt_configs → ClassificationDecisionTablePrompt[]
    ├── prompt_key, kind, prompt_text, llm_config (FK)
    ├── decision_config (FK), questions, input_map (JSON)  # decision model entries
    ├── output_schema (JSON)
    ├── result_variable, variable_mappings (JSON)
```

API: `POST/GET/PUT/PATCH/DELETE /api/classification-decision-table-node/`

## Error Handling

- Pre-computation errors → `next_error_node` (or `END`); row evaluation is skipped.
- Expression / manipulation / prompt errors during a row → `next_error_node` (or `END`); reported as `Condition "<group_name>": ...` or `Prompt "<id>": ...`, or as `Conditions "<first>" to "<last>": ...` when the shared run of several rows fails. An unexpected error shows `Node "<name>" failed.`
- Post-computation errors → `next_error_node` (or `END`).

## Tests

`src/crew/tests/graph/subgraphs/test_classification_decision_table_node.py` covers routing (first-match, fall-through, explicit route terminal with `continue_flag=True`, continue-then-route, default, error→next_error_node), `dock_visible` skipping, field expressions, manipulation write-back, prompt `output_schema` application, and input map path resolution (defaults compared with a regular node's, dynamic keys, failures). The sandbox (`RunPythonCodeService.run_code`) and `litellm.acompletion` are mocked.
