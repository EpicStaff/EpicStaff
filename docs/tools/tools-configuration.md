# Tool Variables Configuration

Python code tools use a unified **`variables`** field to define every input a tool accepts. The list controls, per variable, whether the LLM sees it, the user configures it, or both. A user sets values on the connection of the tool to a surface.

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

| `input_type`  | In LLM args schema | How the code gets it | Required in schema |
|---------------|--------------------|----------------------|--------------------|
| `agent_input` | Yes | In `kwargs`, from the agent call | Yes, if `required: true` |
| `user_input`  | No  | As a module global, from `global_kwargs` (tool connection or default) | Never |
| `mixed`       | Yes | In `kwargs` when the agent passes it; otherwise as a module global, like `user_input` | Yes, if `required: true` (the UI has no Required box for it) |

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
    │    ← tool connection settings on top          │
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

The values of `global_kwargs` are module globals of the tool's code, not arguments of `main()`. Read them with `resolve_setting`, which also replaces a secret reference with the value of the secret. For a blank or missing value it returns its own `default` argument (`None` if omitted), not the variable's `default_value`:

```python
from epicstaff_common import resolve_setting

api_key = resolve_setting(globals(), "api_key")
```

**Override priority of a setting (highest wins):**
tool connection `settings` > the tool's own `python_code.global_kwargs` > variable `default_value`

A blank value set on the connection still replaces the `default_value`. Leave the key out of `settings` to use the default.

For a `mixed` variable the code itself prefers the value the agent passes (see use case 4).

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

Only the values the agent passes are wrapped. A setting read from the module globals is a plain `dict` or `list`.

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

The variable is invisible to the LLM. The `default_value` is injected automatically. The tool connection does not have to set it.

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

The LLM only sees `item`. At runtime, `suffix="_done"` is a module global:

```python
from epicstaff_common import resolve_setting


def main(**kwargs):
    return kwargs["item"] + resolve_setting(globals(), "suffix", "")


# result: "hello_done"
```

---

### 3. user_input set on the tool connection — a value per connection

Use this when the variable has no safe default (e.g., an API key) or when different agents need different values.

A **tool connection** links a Python tool to a surface: a row of `python_tools` on a surface of an agent, or on the inline surface of a flow node. It has its own `name`, `description` and `settings`. A surface can connect the same tool several times, each time with other settings.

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

**Step 2 — Connect the tool to a surface and set the value:**
```http
PATCH /api/surfaces/{id}/
{
  "python_tools": [
    {
      "python_tool": 42,
      "mode": "allow",
      "name": "production_search",
      "description": "",
      "settings": {
        "api_key": "epicstaff_secret(SEARCH_API_KEY)"
      }
    }
  ]
}
```

`python_tools` is the whole list: a connection left out of the request is removed. Send the `id` of a connection the surface already has to keep it.

An empty `name` or `description` falls back to the tool's own. `epicstaff_secret(<name>)` refers to a secret of the organization. The connection stores only the reference, never the value.

At runtime, `api_key` is a module global that holds the reference; `resolve_setting` returns the value of the secret. The LLM never sees either:

```python
from epicstaff_common import resolve_setting


def main(**kwargs):
    return search(kwargs["query"], api_key=resolve_setting(globals(), "api_key"))
```

A connection is refused with HTTP 400 when:
- A key of `settings` is not a `user_input` or `mixed` variable of the tool
- A required `user_input` variable that has no default is not set
- A secret reference is nested in an object or a list; only a top-level string setting can hold one
- The agent would see the same tool name for two allowed connections of the surface
- The surface both connects and denies the same tool
- A denied tool has a `name`, a `description` or `settings`

The value of a setting is not checked against the variable's `type`.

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

The variable is not in `required`. If the agent passes `count=7`, it arrives in `kwargs`. If the agent omits it, the code falls back to the module global, `3`.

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

### Tool connections

An agent has no tool list of its own. It gets the tools connected (`mode: "allow"`) on its surfaces.

A connection has no endpoint of its own. It is written with the surface that holds it:

| Where the tool is connected | Field |
|--------|------|
| A surface of an agent | `python_tools` of `/api/surfaces/{id}/` |
| A flow node | `inline_surface.python_tools` of the task node or agent node |

See [surfaces.md](../agents/surfaces.md) for the full surface contract.
