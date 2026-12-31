# Declare what your backend may do

Your backend calls EpicStaff's API as the plugin's service account in each organization the
plugin is granted to ([Service account API](../reference/service-account-api.md)). The manifest's
`access` is everything that service account may do there. Declare the least you need: the
SuperAdmin approving your plugin and the Org Admins of every organization it is granted to read
the list, with your reasons.

## Declare it

```json
"access": [
  { "resource_type": "flows", "actions": ["read", "create", "update", "use"],
    "reason": "Creates the Weather forecast flow and runs it for you." },
  { "resource_type": "files", "actions": ["read", "create"],
    "reason": "Stores the Weather readme in your organization's storage." },
  { "resource_type": "secrets", "actions": ["read", "create", "use"],
    "reason": "Stores the LLM key an admin enters on the Weather settings page." },
  { "resource_type": "llm_configs", "actions": ["read", "create"],
    "reason": "Creates the LLM config for Weather summaries." }
]
```

- `resource_type` and `actions` are the terms of EpicStaff's Roles page:
  `GET /api/permissions/catalog/` lists every resource type and its permissions. One entry per type.
- `reason` says why, in words an administrator can judge.
- `access` needs a `backend`: only a backend can call EpicStaff.
- Eight types cannot be declared, because their endpoints never accept a plugin's credentials:
  `organizations`, `memberships`, `roles`, `api_keys`, `audit`, `user_audit`, `chats` and
  `dashboard`. Upload refuses them.

## Pick the permissions

Each call needs the permission its endpoint needs from a person:

| To | Declare |
|---|---|
| List or read flows, sessions and a run's result (`GET /api/sessions/{id}/`) | `flows: read` |
| Create a flow, or import one | `flows: create` |
| Change a flow (save it, add nodes) | `flows: update` |
| Run a flow, stop a run, or write schedule, webhook or Telegram trigger nodes | `flows: use` too |
| Store a file in the organization's storage | `files: create` (`files: update` to replace one) |
| Store a secret, and refer to it from a configuration (only secrets the plugin created) | `secrets: create`, `secrets: use` |
| Change the value of a secret the plugin created (`PUT /api/secrets/{id}/value/`) | `secrets: update` |
| Create an LLM configuration; list the LLM models | `llm_configs: create`; `llm_configs: read` |

Writing trigger nodes needs `flows: use` because a trigger starts runs by itself; the review warns
when `flows` has `create` or `update` without `use`: a flow the plugin writes still runs, with its
code, when someone in the organization runs it.

`flows` with `create`, `update` or `use`, and `tools`, `venvs` or `custom_libraries` with `create`
or `update`, also let the plugin have code of its choosing run in EpicStaff's sandbox, through the
flows and tools it writes or runs, and the libraries its venvs install or its packages add. The sandbox has its own network access, and your `outbound_hosts` do not apply to that
code. `tools` `create` or `update` also lets the plugin point an agent at an MCP server outside
your `outbound_hosts`. The review warns about it, so ask for these permissions only when the plugin
needs them. A secret's `update` changes only its value, in place: everything that refers to the
secret uses the new value from its next run.

## What the declaration does not give

- **Nothing outside the organization.** A service account acts only in the organization its
  grant is to; every other organization's rows are "not found".
- **No one else's secrets.** `secrets: use` refers only to secrets the plugin created; a reference
  to any other secret of the organization is refused (`400 invalid`). So is `secrets: update` on
  a secret the plugin did not create.
- **Nothing while it is suspended.** A suspended plugin's keys stop working in that organization,
  and runs that use what it owns there are refused ([the plugin lifecycle](../explanation/lifecycle.md)).
- **Nothing that only people do.** Personal filter presets, favorites, the flow assistant
  and voice sessions refuse service accounts, whatever the declaration.
- **Nothing beyond the declaration on behalf of a person.** Calling on behalf of an Org Admin
  does not add their rights. And calling on behalf of a Viewer does not remove yours: check the
  person's own `epicstaff_permissions` before you do something for them they could not do
  themselves. That answer does not say on which items they hold a permission ([on behalf of a person](../reference/service-account-api.md#on-behalf-of-a-person)).

## What administrators see

- The SuperAdmin reviews the declaration, with your reasons, before approving the package.
- An organization's admin who adds your plugin from the Store sees the declaration too, and can
  add it only when the future permissions of their own role include every permission it declares
  ([The access ceiling](../operator/organization-plugins.md#the-access-ceiling)). The built-in
  Org Admin holds every permission you can declare; a custom role with `organizations.update` that
  lacks some access you declare cannot add your plugin. The less you declare, the more admins can
  add it.
- Org Admins see, under **Settings → Plugin activity**, each plugin acting in their organization
  with its declaration, and every change it made there.
- Everything the service account creates is recorded as the plugin's.

Changing `access` later needs a new version of the plugin and a new approval.
