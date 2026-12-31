# Tool Variables Configuration

Python code tools use a unified **`variables`** field to define every input a tool accepts. A single list replaces the old two-table system (`args_schema` + `PythonCodeToolConfigField`) and controls, per-variable, whether the LLM sees it, the user configures it, or both. A user sets values on the connection of the tool to a surface.

---

## Variable object schema

Each entry in the top-level `variables` list is a JSON object:

```jsonc
{
  "name": "query",              // identifier — the kwarg name in main(**kwargs), or the global name for user_input
  "type": "string",             // see allowed values below
  "description": "...",         // shown to LLM; write clear descriptions for better tool calls
  "input_type": "agent_input",  // routing rule: "agent_input" | "user_input" | "mixed"
  "required": true,             // see the `input_type` table below
  "default_value": null,        // fallback set server-side for user_input and mixed

  // when type = "object" — both `properties` and `required_properties` are required:
  "properties": {               // map of field name → nested descriptor (see "Nested descriptors" below)
    "key": { "type": "string", "description": "..." }
  },
  "required_properties": [      // list of field names from `properties` that must be present;
    "key"                       // pass [] if no field is required
  ],

  // when type = "array" — `item` is required:
  "item": {                     // nested descriptor for each element; the array is homogeneous
    "type": "string",
    "description": "..."
  }
}
```

**Allowed `type` values:** `string`, `integer`, `number`, `boolean`, `object`, `array`, `any`

### Nested descriptors

Values inside `properties` and `item` are **nested descriptors** — same shape as a top-level variable but **without** `name`, `input_type`, and `required` (these only make sense at the top level, where the variable participates in tool routing). A nested descriptor has:

| Field | Required | Notes |
|---|---|---|
| `type` | yes | One of the allowed values |
| `description` | no | Shown to LLM; defaults to empty |
| `default_value` | no | Same semantics as top-level |
| `properties` + `required_properties` | only if `type === "object"` | Both required when type is `object` |
| `item` | only if `type === "array"` | Required when type is `array` |

Nesting can go arbitrarily deep: object inside object, array of objects, array of arrays.

### Full example

A tool variable describing a user profile with three primitive fields, a nested object (`address`), and a nested array of strings (`tags`):

```jsonc
{
  "name": "user",
  "type": "object",
  "description": "User profile to look up",
  "input_type": "agent_input",
  "required": true,

  "default_value": {                       // plain JSON object — no descriptor metadata inside
    "username": "rick",
    "age": 70,
    "address": { "city": "Berlin", "zip": "10115" },
    "tags": ["admin", "active"]
  },

  "properties": {
    "username": {
      "type": "string",
      "description": "Login identifier"
    },
    "age": {
      "type": "number",
      "description": "Age in years"
    },
    "address": {                           // nested object — recursive structure
      "type": "object",
      "description": "Mailing address",
      "properties": {
        "city": { "type": "string", "description": "City name" },
        "zip":  { "type": "string", "description": "Postal code" }
      },
      "required_properties": ["city"]      // empty array is also valid: []
    },
    "tags": {                              // array of strings
      "type": "array",
      "description": "User tags",
      "item": {
        "type": "string",
        "description": "Single tag"
      }
    }
  },
  "required_properties": ["username", "address"]
}
```

Note the separation:
- **`properties` / `item`** describe the **structure** (recursive — values are again descriptors)
- **`default_value`** holds the **literal data** (a plain JSON dict/list/value — no `"type"` keys inside)

---

## `input_type` — the routing field

| `input_type`  | In LLM args schema | How the code receives it | Required in schema |
|---------------|--------------------|---------------------|--------------------|
| `agent_input` | Yes | `kwargs`, from the agent call | Yes, if `required: true` |
| `user_input`  | No  | Module global, via `global_kwargs` (default or connection setting) | Never |
| `mixed`       | Yes | `kwargs` when the agent passes it; the default or connection setting is a module global | Yes, if `required: true` (the UI has no Required box for it) |

A `user_input` variable with `required: true` and no `default_value` must be set on every surface connection of the tool.

---

## Runtime data flow

```
Tool definition (variables list)
           │
           ▼
    converter_service
    ┌──────────────────────────────────────────────┐
    │  builds args_schema                           │
    │    ← agent_input + mixed variables only       │
    │                                               │
    │  builds global_kwargs                         │
    │    ← user_input + mixed default_values        │
    │    ← connection `settings` override on top    │
    └──────────────────────────────────────────────┘
           │                       │
           ▼                       ▼
    LLM tool schema          global_kwargs
    (what agent sees)        (server-side injection)
           │                       │
           └──────────┬────────────┘
                      ▼
             sandbox execution
             globals().update(global_kwargs)
             main(**agent_kwargs)
```

`global_kwargs` never arrive in `main`'s `kwargs`. Read them with `resolve_setting(globals(), "<name>", <default>)` from `epicstaff_common`: it returns the default for a blank value and fills in `epicstaff_secret(<name>)` markers.

**Override priority (highest wins):**
connection `settings` > the code's own `global_kwargs` > variable `default_value`. For a `mixed` variable, the code itself must prefer the value in `kwargs` (see use case 4).

---

## Python types in `main()`

When a variable's `type` is `object` or `array`, the value the agent passes to `main(**kwargs)` is wrapped (a value set as a module global stays a plain `dict` or `list`):

| Variable `type` | Python type received by `main()` |
|----|----|
| `string` | `str` |
| `integer` | `int` |
| `number` | `int` or `float` |
| `boolean` | `bool` |
| `object` | `DotDict` (attribute access supported) |
| `array` | `DotList` |
| `any` | whatever JSON value the agent passes |

`DotDict` and `DotList` come from `shared.dotdict` and allow attribute-style access into nested data:

```python
# Variable: { "name": "user", "type": "object", ... }
def main(**kwargs):
    return kwargs["user"].name  # attribute access works
    # equivalent to kwargs["user"]["name"]
```

For nested `object`-in-`array` or `array`-in-`object` structures, the wrapping is applied recursively.

---

## Use cases

### 1. All agent_input — LLM must supply everything

The LLM is responsible for all arguments. No server-side injection.

```json
{
  "name": "name_formatter",
  "description": "Combine a first and last name.",
  "variables": [
    {
      "name": "first_name",
      "type": "string",
      "description": "Person's first name",
      "input_type": "agent_input",
      "required": true,
      "default_value": null
    },
    {
      "name": "last_name",
      "type": "string",
      "description": "Person's last name",
      "input_type": "agent_input",
      "required": true,
      "default_value": null
    }
  ]
}
```

LLM schema produced:
```json
{
  "properties": {
    "first_name": { "type": "string", "description": "Person's first name" },
    "last_name":  { "type": "string", "description": "Person's last name"  }
  },
  "required": ["first_name", "last_name"]
}
```

```python
def main(**kwargs):
    return f"{kwargs['first_name']} {kwargs['last_name']}"
```

---

### 2. user_input with default — injected silently

The variable is invisible to the LLM. The `default_value` is set automatically as a module global.

```json
{
  "variables": [
    {
      "name": "item",
      "type": "string",
      "description": "Item to process",
      "input_type": "agent_input",
      "required": true,
      "default_value": null
    },
    {
      "name": "suffix",
      "type": "string",
      "description": "Suffix appended server-side",
      "input_type": "user_input",
      "required": false,
      "default_value": "_done"
    }
  ]
}
```

The LLM only sees `item`. At runtime, `suffix="_done"` arrives as a module global:

```python
from epicstaff_common import resolve_setting


def main(**kwargs):
    return kwargs["item"] + resolve_setting(globals(), "suffix", "")


# result: "hello_done"
```

---

### 3. user_input set on the surface connection — per-connection values and secrets

Use this when the variable has no safe default (e.g., an API key) or when different agents need different values.

**Step 1 — Define the tool:**
```json
{
  "variables": [
    {
      "name": "query",
      "type": "string",
      "description": "Search query",
      "input_type": "agent_input",
      "required": true,
      "default_value": null
    },
    {
      "name": "api_key",
      "type": "string",
      "description": "API key for the search service",
      "input_type": "user_input",
      "required": true,
      "default_value": null
    }
  ]
}
```

**Step 2 — Set the value on the tool's connection to a surface:**
```http
PATCH /api/surfaces/{id}/
{
  "python_tools": [
    {
      "python_tool": 42,
      "mode": "allow",
      "name": "production_search",
      "description": "",
      "settings": { "api_key": "epicstaff_secret(SEARCH_API_KEY)" }
    }
  ]
}
```

`python_tools` replaces the surface's whole list. `epicstaff_secret(<name>)` refers to a secret of the organization, so the value itself is never stored on the connection. A tool can be connected several times, each time with its own `name`, `description` and `settings`.

At runtime the code reads the value with `resolve_setting(globals(), "api_key")`; the LLM never sees it.

Validation rules for `settings`:
- Only `user_input` and `mixed` variables may appear → otherwise HTTP 400
- A required `user_input` variable with no default must be set → otherwise HTTP 400
- A secret marker may only be in a top-level string value → otherwise HTTP 400

---

### 4. mixed — LLM can override a server default

The LLM sees the variable as optional (with `required: false`) and may pass a value. If it doesn't, the code falls back to the module global, which holds the connection setting or `default_value`.

```json
{
  "variables": [
    {
      "name": "item",
      "type": "string",
      "description": "Item to repeat",
      "input_type": "agent_input",
      "required": true,
      "default_value": null
    },
    {
      "name": "count",
      "type": "number",
      "description": "How many times to repeat (default: 3)",
      "input_type": "mixed",
      "required": false,
      "default_value": 3
    }
  ]
}
```

LLM schema for `count`:
```json
"count": { "type": "number", "description": "How many times to repeat (default: 3)", "default": 3 }
```

The variable is not in `required`. If the agent omits it, `kwargs` has no `count` and the global `count` is 3. If the agent passes `count=7`, it arrives in `kwargs`.

```python
from epicstaff_common import resolve_setting


def main(**kwargs):
    count = kwargs.get("count", resolve_setting(globals(), "count", 1))
    return f"{kwargs['item']}*{count}"
```

---

## API reference

### `/api/python-code-tool/`

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/python-code-tool/` | List all tools; response includes full `variables` array |
| `POST` | `/api/python-code-tool/` | Create a tool; `name`, `description`, `python_code` required |
| `GET` | `/api/python-code-tool/{id}/` | Retrieve single tool |
| `PUT` | `/api/python-code-tool/{id}/` | Full update (rejected for built-in tools) |
| `PATCH` | `/api/python-code-tool/{id}/` | Partial update (built-in tools accept only `labels`) |
| `DELETE` | `/api/python-code-tool/{id}/` | Move to the recycle bin (rejected for built-in tools) |
| `POST` | `/api/python-code-tool/{id}/copy/` | Duplicate tool; `variables` are copied as-is |

Minimal create body:
```json
{
  "name": "my_tool",
  "description": "What this tool does (shown to LLM).",
  "python_code": {
    "code": "def main(**kwargs): return str(kwargs)",
    "entrypoint": "main",
    "global_kwargs": {}
  },
  "variables": []
}
```

### `/api/python-code-tool-configs/`

Stored tool configurations. They are exported with the tool, but no run reads them: an agent run takes its values from the surface connection.

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/python-code-tool-configs/` | List all configs |
| `POST` | `/api/python-code-tool-configs/` | Create config; validated against tool's variables |
| `GET` | `/api/python-code-tool-configs/{id}/` | Retrieve config |
| `PUT` | `/api/python-code-tool-configs/{id}/` | Full update (re-validates) |
| `PATCH` | `/api/python-code-tool-configs/{id}/` | Update (re-validates). Send `name`, `tool` and the full `configuration`: without `name` or `tool` it is a 400, and a missing `configuration` counts as empty, so the stored values are replaced with nulls (or a 400 if a variable is required) |
| `DELETE` | `/api/python-code-tool-configs/{id}/` | Delete |

### Referencing a tool from an Agent

An agent has no tool list of its own. It gets the tools connected (`mode: "allow"`) on its surfaces; see [../agents/surfaces.md](../agents/surfaces.md).

---

## Migration from the old system

Previously, tools used two separate mechanisms:

| Old | New |
|-----|-----|
| `PythonCodeTool.args_schema` (JSON Schema) | Variables with `input_type: "agent_input"` |
| `PythonCodeToolConfigField` records | Variables with `input_type: "user_input"` |
| `PythonCodeToolConfigField.default_value` | Variable's `default_value` |

Migration `0170_pythoncodetool_variables_drop_args_schema` converted all existing data automatically:
- Each `args_schema.properties` entry → `agent_input` variable
- Each `PythonCodeToolConfigField` row → `user_input` variable
- `args_schema` column and `PythonCodeToolConfigField` table were removed

Built-in tools are re-uploaded on every `upload_models` run and receive their variables from their bundled metadata.
