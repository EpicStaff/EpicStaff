# Tool Variables — Frontend Integration Guide

This guide describes what the frontend needs to render and submit for the variables of a Python code tool.

---

## 1. Tool create / edit form — Variables editor

The `variables` field is a list sent as part of `POST /api/python-code-tool/` or `PATCH /api/python-code-tool/{id}/`.

### Fields per variable row

| Field | Control | Visibility |
|-------|---------|------------|
| `name` | Text input | Always |
| `type` | Dropdown | Always |
| `description` | Textarea | Always |
| `input_type` | Dropdown / radio | Always |
| `required` | Checkbox | Hide when `input_type === "mixed"` |
| `default_value` | Type-sensitive input | Always |
| `properties` | Nested key→type editor | Show only when `type === "object"` |
| `required_properties` | Multi-select / tag input | Show only when `type === "object"` |
| `item` | Sub-schema editor | Show only when `type === "array"` |

### Allowed `type` values (for dropdown)

`string`, `integer`, `number`, `boolean`, `object`, `array`

### Conditional rules summary

```
input_type === "agent_input"
  → show default_value (only a hint in the LLM schema)
  → required checkbox is active

input_type === "user_input"
  → show default_value
  → required checkbox is active (a required user_input without a default must be set on the tool connection)

input_type === "mixed"
  → show default_value
  → hide required checkbox

type === "object"
  → show properties editor
  → show required_properties picker

type === "array"
  → show item editor
```

### Minimal variable object sent to server

```json
{
  "name": "query",
  "type": "string",
  "description": "Search query from the user",
  "input_type": "agent_input",
  "required": true,
  "default_value": null
}
```

### Full create body example

```http
POST /api/python-code-tool/
Content-Type: application/json

{
  "name": "search_api_tool",
  "description": "Call a search API with user query. Use when asked to search for information.",
  "python_code": {
    "code": "from epicstaff_common import resolve_setting\n\n\ndef main(**kwargs):\n    return search(kwargs[\"query\"], resolve_setting(globals(), \"api_key\"))",
    "entrypoint": "main",
    "global_kwargs": {}
  },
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
    },
    {
      "name": "max_results",
      "type": "number",
      "description": "Max results (agent can override, default 10)",
      "input_type": "mixed",
      "required": false,
      "default_value": 10
    }
  ]
}
```

---

## 2. Tool connection form

A tool connection links a Python tool to a surface. This form lets users set the values of the `user_input` and `mixed` variables for one connection. A surface can hold several connections of the same tool, each with its own values.

### Rendering the form

1. Fetch the tool: `GET /api/python-code-tool/{id}/`
2. From the response, read `variables`.
3. Filter: show only variables where `input_type === "user_input"` or `input_type === "mixed"`.
4. Show a `name` and a `description` field. When they are empty, the agent sees the tool's own name and description.
5. For each variable, render an input control matching its `type`. A text setting can also hold a reference to a secret of the organization.
6. Mark the variable as required if `input_type === "user_input"`, `required === true` and it has no `default_value`.
7. For an existing connection: pre-fill from its `settings`.

| `type` | Control |
|--------|---------|
| `string` | Text input |
| `integer`, `number` | Number input |
| `boolean` | Toggle / checkbox |
| `object` | JSON textarea |
| `array` | JSON textarea |

The editor is `ToolConnectionEditorComponent` (`features/agent-definitions/.../surface-card/tool-connection-editor/`).

### Submit

A connection is saved with its surface, in `python_tools` (or in `inline_surface.python_tools` of a flow node):

```http
PATCH /api/surfaces/{id}/
Content-Type: application/json

{
  "python_tools": [
    {
      "id": 7,
      "python_tool": 42,
      "mode": "allow",
      "name": "production_search",
      "description": "",
      "settings": {
        "api_key": "epicstaff_secret(SEARCH_API_KEY)",
        "max_results": 20
      }
    }
  ]
}
```

Send the whole list: a connection left out is removed. Send `id` for a connection the surface already has and leave it out for a new one. A denied tool (`"mode": "deny"`) has no `name`, `description` or `settings`.

### Server validation errors (HTTP 400)

Errors are keyed by the index of the connection in the list and by its field.

| Scenario | Error message |
|----------|--------------|
| Key in `settings` that is not a `user_input` or `mixed` variable | `"Not user-set variables of the tool: ['<name>']."` |
| Required `user_input` variable without a default not set | `"Required and not set: ['<name>']."` |
| Secret reference nested in an object or a list | `"A secret may only be used in a top-level string setting, not nested in: ['<name>']."` |
| The surface both connects and denies the same tool | `"The surface both connects and denies this tool."` |
| `name`, `description` or `settings` on a denied tool | `"A denied tool has no connection to configure."` |
| Two allowed connections with the same name for the agent | `"The agent would see the same tool name '<name>' as connection <index>; give the connection its own name."` |

---

## 3. Wiring tools to an agent

An agent has no tool list. In a flow it gets the tools connected on the surfaces of the node that runs it; in a voice session, those of its default surfaces. See [../agents/surfaces.md](../agents/surfaces.md).

---

## 4. Tool detail / read-only view

When displaying a tool's variables (e.g., on a detail page or tooltip), suggest this layout per variable:

```
[AGENT]   query       string    required    "Search query from the user"
[USER]    api_key     string    required    "API key"
[MIXED]   max_results number    optional    default: 10   "Max results"
```

Badge colours (suggestion):
- `AGENT` → blue (LLM-controlled)
- `USER` → amber (set on the tool connection)
- `MIXED` → green (LLM-optional, server fallback)

---

## 5. Import / Export

The `variables` field is included in tool export payloads by default. No special handling is needed — it serializes as a plain JSON array alongside the other tool fields.

Old exports that contain `args_schema` or `python_code_tool_config_fields` are converted to `variables` on import.

---

## Quick reference: endpoints

| Endpoint | Used for |
|----------|----------|
| `GET /api/python-code-tool/` | List tools for picker |
| `POST /api/python-code-tool/` | Create tool |
| `GET /api/python-code-tool/{id}/` | Read variables to build the connection form |
| `PUT/PATCH /api/python-code-tool/{id}/` | Update tool variables |
| `POST /api/python-code-tool/{id}/copy/` | Duplicate tool |
| `GET /api/surfaces/{id}/` | Load the tool connections of a surface |
| `PATCH /api/surfaces/{id}/` | Save the tool connections of a surface |
