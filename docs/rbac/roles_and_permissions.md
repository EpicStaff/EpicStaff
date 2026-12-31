# Roles and Permissions

The permissions surface FE consumes to render role tables, gate UI
actions, and resolve the caller's effective access inside an active
organization. This doc covers the permission catalog, the per-user
effective-permissions endpoints (single-org and cross-org), the flat
role management surface (list / detail / create / update / delete),
and the `X-Organization-Id` header contract. Built-in roles are
immutable; custom roles are organization-scoped and fully manageable
by anyone holding the relevant ROLES permission in that org.

A custom role's permissions per resource type are its **future permissions**: what it
gets on a future item (the role editor's row "Future flow permissions"). On flows, agents,
tools, knowledge sources, secrets, and files and folders, a custom role can also hold a
rule for one item that replaces them; see
[per_entity_permissions.md](per_entity_permissions.md) for admins and
[adr/README.md](adr/README.md) for the design decisions.

Base URL in examples: `http://localhost:8000`.

---

## Quick reference

| Method | Path | Auth |
|---|---|---|
| GET | `/api/permissions/catalog/` | required |
| GET | `/api/permissions/me/` | required + `X-Organization-Id` |
| GET | `/api/permissions/me/orgs/` | required |
| GET | `/api/admin/roles/` | `HasResourcePermissionAnywhere(ROLES, READ)` |
| GET | `/api/admin/roles/{id}/` | READ in the role's org |
| POST | `/api/admin/roles/` | CREATE in body `org_id` + ceiling |
| PATCH | `/api/admin/roles/{id}/` | UPDATE in role's org + ceiling |
| POST | `/api/admin/roles/{id}/duplicate/` | READ on the source + CREATE in the target org + ceiling |
| DELETE | `/api/admin/roles/{id}/` | DELETE in role's org |
| GET | `/api/admin/roles/?assignable_org_ids=1,2` | same as list — filters by the caller's future permissions |
| GET | `/api/admin/roles/{id}/entity-permissions/` (and `files/`) | READ in the role's org |
| GET | `/api/admin/roles/entity-permissions/` (and `files/`) | CREATE in `org_id` |

---

## The `X-Organization-Id` header

The header carries the **active organization** — the workspace the
caller is currently operating in. It is a runtime selection, not a
session-persisted setting. Two distinct concepts:

- **Active org (header)** — set by the FE interceptor on every
  active-context request. The backend resolves the caller's role +
  permissions in that org and gates the response.
- **Target org (URL path)** — embedded in admin URLs like
  `/api/admin/organizations/{id}/...`. The header is ignored on
  these endpoints; the path wins. Used by superadmin and cross-org
  admins to operate on one specific org without switching active
  context.

Required on `/api/permissions/me/` and other active-context resource
endpoints outside this doc's scope. Missing or non-integer value →
`400 org_context_required`. Header points to an org the caller is not
a member of (and is not superadmin) → `403 org_membership_required`.
Header points to a deactivated org the caller is a member of, or the
caller is superadmin → `403 organization_deactivated`.
Superadmin sets any active `org_id` and bypasses the membership check.

The role management endpoints below do **not** consult this header at
all. `GET /api/admin/roles/` is cross-org by design (see its own
section below); detail/create/update/delete resolve their org from
the role row itself (detail/update/delete) or from `org_id` in the
request body (create) — never from a header.

`/api/profile/` is the **soft-fail exception** — when the header is
absent, malformed, or points to an inaccessible org, both
`active_organization_id` and `active_permissions` come back `null` and
the rest of the response is unchanged. The boot endpoint must remain
reachable for zero-membership users and users whose only orgs are
deactivated.

`/api/permissions/catalog/` ignores the header — the taxonomy is
static and global. So does `/api/permissions/me/orgs/` — it is
inherently multi-org.

---

## `GET /api/permissions/catalog/`

Static taxonomy used to render the permission matrix UI. Independent
of caller and org. Cache-friendly.

**Auth:** required. **Header:** none.

**Response 200:**

```json
{
  "actions": [
    { "code": "read",   "label": "View",   "bit": 2 },
    { "code": "create", "label": "Create", "bit": 1 },
    { "code": "update", "label": "Edit",   "bit": 4 },
    { "code": "delete", "label": "Delete", "bit": 8 },
    { "code": "export", "label": "Export", "bit": 16 },
    { "code": "use",    "label": "Use",    "bit": 64 }
  ],
  "resource_types": [
    { "code": "organizations",     "label": "Organizations",        "group": "admin",     "description": "Rename and manage organization settings", "applicable_actions": ["read", "update"], "platform_actions": ["create", "delete"] },
    { "code": "memberships",       "label": "Memberships",          "group": "admin",     "description": "Add, remove, and re-role members within an organization", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "roles",             "label": "Roles",                "group": "admin",     "description": "Create/edit custom roles and assign to users", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "api_keys",          "label": "API Keys",             "group": "admin",     "description": "Members' personal API keys — view and revoke", "applicable_actions": ["read", "delete"], "platform_actions": [] },
    { "code": "flows",             "label": "Flows",                "group": "workspace", "description": "Workflow definitions and their nodes", "applicable_actions": ["create", "read", "update", "delete", "export", "use"], "platform_actions": [] },
    { "code": "agents",            "label": "Agents",               "group": "workspace", "description": "AI agent configurations", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "tools",             "label": "Tools",                "group": "workspace", "description": "Tool definitions and configurations", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "surfaces",          "label": "Surfaces",             "group": "workspace", "description": "Agent tool/storage/knowledge access surfaces", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "knowledge_sources", "label": "Knowledge",            "group": "workspace", "description": "RAG collections and embeddings", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "files",             "label": "Storage (Files)",      "group": "workspace", "description": "Files and folders in organization storage", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "projects",          "label": "Projects",             "group": "workspace", "description": "Organize AI agents and tasks", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "llm_configs",       "label": "LLM Configs",          "group": "config",    "description": "LLM model configurations and settings", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "secrets",           "label": "Secrets",              "group": "config",    "description": "Provider credentials and sensitive configuration. Edit replaces a value for everything that uses the secret", "applicable_actions": ["create", "read", "update", "delete", "use"], "platform_actions": [] },
    { "code": "audit",             "label": "Flow Session Audit",   "group": "admin",     "description": "Org-wide session execution trace: browse and export", "applicable_actions": ["read", "export"], "platform_actions": [] },
    { "code": "user_audit",        "label": "User Actions Audit",   "group": "admin",     "description": "Org-wide log of who changed what: browse and export", "applicable_actions": ["read", "export"], "platform_actions": [] },
    { "code": "voice",             "label": "Voice",                "group": "config",    "description": "Voice model configurations and settings", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "webhooks",          "label": "Webhooks",             "group": "config",    "description": "Webhook trigger ingress routes and their auth configuration", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "key_value_tables",  "label": "Key-Value Tables",     "group": "workspace", "description": "Key-value tables that flows read and write across runs", "applicable_actions": ["create", "read", "update", "delete"], "platform_actions": [] },
    { "code": "venvs",             "label": "Venvs",                "group": "workspace", "description": "Python virtual environments that back code nodes and python tools", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "custom_libraries",  "label": "Custom Libraries",     "group": "workspace", "description": "Private Python packages the organization uploads for its venvs to install", "applicable_actions": ["create", "read", "update", "delete", "export"], "platform_actions": [] },
    { "code": "chats",             "label": "Conversations",        "group": "workspace", "description": "Flows exposed as chats, their conversations and the operator inbox", "applicable_actions": ["create", "read", "update", "delete", "use"], "platform_actions": [] },
    { "code": "dashboard",         "label": "Dashboard",            "group": "admin",     "description": "Organization statistics: sessions, token usage and resource totals", "applicable_actions": ["read"], "platform_actions": [] }
  ]
}
```

The example is shortened: the response also lists `audit`, `user_audit`, `venvs`,
`custom_libraries`, `chats` and `dashboard`. `chats`, `dashboard` and `voice` are left
out while the feature is turned off.

`actions[]` lists every permission, **in matrix column order** — render the
columns in the order given rather than sorting client-side. Each
`resource_types[].applicable_actions` is the subset of permissions that
make sense for that resource **and are grantable into a custom role** —
the matrix is resource rows × permission columns, and cells outside
`applicable_actions` render as `—` (cannot be checked). `group`
(`admin` / `workspace` / `config`) sections the matrix in the UI.

Every resource also carries **`platform_actions`** — global,
superadmin-only permissions that are **never grantable** into a custom role.
It is `[]` for every resource except `organizations`, whose `create`
(create a new org) and `delete` (deactivate/reactivate) are platform-level.
Render `platform_actions` cells as disabled / "superadmin-only". Submitting
a platform permission in a role's `permissions[]` is a `400 invalid`
("platform-level … cannot be granted").

Each entry also carries **`entity_actions`**: the permissions a rule on one item of the
type may hold, for example `["read", "update", "delete", "export", "use"]` on `flows`;
`[]` for a type without item rules. `create` is never in it, though a rule on a folder
may hold it.

Each entry additionally carries **`recommended_with`**, elided from the
listing above for brevity — see the next section.

The `chats`, `dashboard` and `voice` rows are left out while `CHAT_ENABLED`,
`DASHBOARD_ENABLED` or `REALTIME_ENABLED` is false.

### `recommended_with`

Permissions worth granting alongside another. **Advisory only** — nothing
here is enforced, and a role that ignores every recommendation saves
normally. One rule is enforced apart from these hints: every permission needs
`read` on the same resource type next to it (`400` otherwise), except
`create` alone in a rule on a folder. It exists so the matrix UI can nudge the author toward a
coherent role instead of one that grants edit rights without the read
access needed to use them.

```json
{
  "code": "flows",
  "applicable_actions": ["create", "read", "update", "delete", "export", "use"],
  "platform_actions": [],
  "recommended_with": {
    "create": [
      { "resource_type": "flows",       "action": "read" },
      { "resource_type": "projects",    "action": "read" },
      { "resource_type": "llm_configs", "action": "read" }
    ],
    "read": [
      { "resource_type": "projects",    "action": "read" },
      { "resource_type": "llm_configs", "action": "read" }
    ],
    "update": [
      { "resource_type": "flows",       "action": "read" },
      { "resource_type": "projects",    "action": "read" },
      { "resource_type": "llm_configs", "action": "read" }
    ],
    "delete": [{ "resource_type": "flows", "action": "read" }],
    "export": [{ "resource_type": "flows", "action": "read" }],
    "use":    [{ "resource_type": "flows", "action": "read" }]
  }
}
```

Keys are permission codes; values are the cells to suggest when that permission is
checked. **Every permission in `applicable_actions` is a key** — an empty list
where nothing is recommended — so you can index without nil-checks. Permissions
in `platform_actions` never appear: they cannot be granted, so a suggestion
on them is unreachable.

The shape of the advice:

- **Reading** a resource suggests reading whatever it references — a flow
  points at projects and LLM configs, an agent at its surfaces and LLM
  configs, a surface at tools, files and knowledge sources.
- **Creating or editing** suggests the resource's own `read` plus everything
  that read suggests. You cannot sensibly author what you cannot see.
- **Deleting, exporting and running** suggest only the resource's own `read`.
  Exceptions: `venvs:export` also suggests `custom_libraries:read`, and
  `tools:export`, `audit:export` and `user_audit:export` suggest nothing.

Suggestions are direct, not transitive: `projects:create` recommends
`flows:create`, and `flows:create` has recommendations of its own. Look up
each cell as the user accepts it and the chain unfolds one step at a time,
which keeps the initial suggestion short and lets the user stop early.

Agents are the clearest case of that chain. An agent does not point at
tools or knowledge itself — a **surface** is the join between an agent and
what it may touch, holding the python and MCP tools, the storage files and
the knowledge collections. So `agents:read` suggests `surfaces:read`, and
accepting that suggestion surfaces the next step (`tools`, `files`,
`knowledge_sources`) rather than presenting all of it at once.

One suggestion is deliberately looser than a foreign key: `agents:update`
suggests `voice:read`, although an agent reaches voice only through a surface
whose `place` is `realtime`. Editing an agent that speaks is hard to reason
about without seeing its voice configuration, so the suggestion is worth the
indirection. Nothing here is enforced either way.

The shape holds however small the resource is. `api_keys` has only two
applicable permissions and one recommendation:

```json
{
  "code": "api_keys",
  "applicable_actions": ["read", "delete"],
  "platform_actions": [],
  "recommended_with": {
    "read": [],
    "delete": [{ "resource_type": "api_keys", "action": "read" }]
  }
}
```

---

## `GET /api/permissions/me/`

The caller's effective permissions in the active organization. The FE
caches this after login (and after every org switch) to drive UI
gating.

**Auth:** required. **Header:** `X-Organization-Id` required.

**Response 200 — non-superadmin caller:**

```json
{
  "org_id": 1,
  "is_superadmin": false,
  "role": { "id": 3, "name": "Member" },
  "permissions": {
    "organizations": [],
    "memberships": [],
    "roles": [],
    "api_keys": [],
    "flows": ["create", "read", "update", "use"],
    "agents": ["create", "read", "update"],
    "projects": ["create", "read", "update"],
    "llm_configs": ["read"]
  }
}
```

The example is shortened to eight resource types. Every `resource_types[].code` from the
catalog is always present in `permissions`, with `[]` for resources the role has no permission on
— the FE can index by key without nil-checks.

A permission is listed when the role holds it in its future permissions **or on at least
one item**. What the caller may do on one item is in that item's `entity_actions_allowed`.

**Response 200 — superadmin caller:**

```json
{ "org_id": 1, "is_superadmin": true, "role": null, "permissions": "*" }
```

`permissions: "*"` is the wildcard — superadmin can do anything on any
resource in any org. Treat as "every cell checked" for matrix renders
and skip per-permission gating.

**Errors:** `400 org_context_required`, `403 org_membership_required`,
`403 organization_deactivated`, `404 organization_not_found`.

---

## `GET /api/permissions/me/orgs/`

The caller's effective permissions across **every** organization they
belong to, in one round trip. Used by multi-org UI (org switcher, an
"all my orgs" view) so the FE doesn't have to call
`/api/permissions/me/` once per org.

**Auth:** required. **Header:** none — the endpoint is inherently
multi-org, so there is no single active org to select.

**Response 200 — superadmin caller:**

```json
{ "is_superadmin": true, "permissions": "*" }
```

Superadmin short-circuits to the wildcard without enumerating orgs —
`orgs` is omitted entirely.

**Response 200 — non-superadmin caller:**

```json
{
  "is_superadmin": false,
  "orgs": [
    {
      "org": { "id": 1, "name": "Acme" },
      "role": { "id": 2, "name": "Org Admin" },
      "permissions": {
        "roles": ["create", "read", "update", "delete"],
        "flows": ["create", "read", "update", "delete", "export", "use"]
      }
    },
    {
      "org": { "id": 2, "name": "Beta" },
      "role": { "id": 3, "name": "Member" },
      "permissions": { "roles": [], "flows": ["create", "read", "update", "use"] }
    }
  ]
}
```

One entry per organization the caller has a membership row in. Each
entry's `permissions` uses the same per-resource permission-list shape as
`/api/permissions/me/`, just nested under its own org.

**User API key caller:** a key acts only in its own organization, so `orgs`
holds that organization alone (none if it is inactive or the owner is no
longer a member). A superadmin's key gets this form too, with
`"is_superadmin": true` and that entry's `"role": null, "permissions": "*"`.

**Errors:** none beyond the standard 401 for unauthenticated callers.

---

## `GET /api/admin/roles/`

List roles visible to the caller — every built-in role, plus every
custom role in an organization the caller can READ. Cross-org by
design: there is one caller-wide list, not one list per org, and no
active-org selection is involved.

**Auth:** `HasResourcePermissionAnywhere(ROLES, READ)` — passes if the
caller is superadmin, or holds READ on ROLES in **at least one** org.
This is a coarse door gate; which orgs' custom roles actually come
back is then resolved per-org inside the query (see `?org_ids=`
below). **Header:** none.

**Query params:**

- `?org_ids=1,2` — restrict the custom-role results to these org ids
  (comma-separated integers). Requesting an org id the caller cannot
  READ roles in (and is not superadmin) fails loud — `403
  permission_denied` for the whole request. It never silently drops
  the forbidden id and returns the rest.
- Omitted — every custom role in every org the caller can READ.
  Superadmin gets every custom role in every org, unfiltered.
- `?search=` — case-insensitive substring match on the name or
  description. Applies to `results` and to `built_in_roles`.
- `?page=`, `?page_size=` — standard pagination over `results` only
  (default page size 50, max 200).

**Response 200:**

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 5,
      "name": "Billing Manager",
      "description": "Manage billing and secrets",
      "is_built_in": false,
      "scope": "org",
      "org_id": 1,
      "org": { "id": 1, "name": "Acme Inc" },
      "assigned_count": 2,
      "assigned_by_org": [{ "org": { "id": 1, "name": "Acme Inc" }, "count": 2 }],
      "permissions": [
        { "resource_type": "secrets", "actions": ["read", "use"] }
      ]
    }
  ],
  "built_in_roles": [
    {
      "id": 2,
      "name": "Org Admin",
      "description": "Full administrative authority within the organization.",
      "is_built_in": true,
      "scope": "org",
      "org_id": null,
      "org": null,
      "assigned_count": 3,
      "assigned_by_org": [
        { "org": { "id": 1, "name": "Acme Inc" }, "count": 2 },
        { "org": { "id": 2, "name": "Beta" }, "count": 1 }
      ],
      "permissions": [
        { "resource_type": "flows", "actions": ["create", "read", "update", "delete", "export", "use"] }
      ]
    },
    {
      "id": 1,
      "name": "Superadmin",
      "description": "Global administrator. Authority comes from the account's superadmin flag, so this role holds no permissions.",
      "is_built_in": true,
      "scope": "global",
      "org_id": null,
      "org": null,
      "assigned_count": 0,
      "assigned_by_org": [],
      "permissions": []
    }
  ]
}
```

Field notes:

- `results` — **custom roles only** (`is_built_in: false`), paginated.
  `count` / `next` / `previous` describe this list alone.
- `built_in_roles` — the unpaginated set of the four built-in roles
  (Superadmin, Org Admin, Member, Viewer), ordered by name. Not affected
  by `?org_ids=` or pagination — every caller who passes the door gate
  sees all four, unless `?search=` or `?assignable_org_ids=` narrows them.
  Their `assigned_count` and `assigned_by_org` do vary by caller and by
  `?org_ids=`, because those describe holders rather than the role itself.
- `is_built_in: true` — protected from edit / delete (see "Built-in
  immutability" below).
- `scope` — `"global"` for Superadmin, `"org"` for every other role.
- `org` / `org_id` — `null` for built-in roles; the owning org for
  custom roles.
- `assigned_count` — how many people hold this role **in the organizations
  this response covers**: the `?org_ids=` selection when you send one,
  otherwise every organization where you hold `roles` `read`. A superadmin is
  unfiltered. It is always the sum of `assigned_by_org[].count`.
- `assigned_by_org` — the same figure broken down per organization, ordered by
  organization name, case-insensitively. Organizations with no holders are omitted, so an
  unassigned role comes back with `[]`. A custom role has at most one entry —
  its own organization, omitted entirely when the role has no holders. A built-in role has
  one entry per organization in scope, because the same role row is shared by
  every organization.
- The **Superadmin** row always reports `assigned_count: 0` and
  `assigned_by_org: []`. Superadmin authority is the account's
  `is_superadmin` flag, not a membership row, so a count there would be
  meaningless. To count superadmins, use
  `GET /api/admin/users/?is_superadmin=true` (superadmin only).
- `permissions[]` for the Superadmin row is **empty** — authority is
  the flag, not the bitmask. Render Superadmin as "all cells checked"
  without consulting `permissions`.

**Errors:** `400 org_context_required` (malformed `org_ids`),
`403 permission_denied` (forbidden `org_ids` entry, or the door gate
itself).

---

## `GET /api/admin/roles/{id}/`

Single role detail. Same shape as one element of `results` /
`built_in_roles` above. This route does not parse `?org_ids=`, so a
built-in role's `assigned_count` and `assigned_by_org` here always cover
every organization the caller can read roles in.

**Auth:** built-in roles are visible to anyone who clears the door gate
(READ on ROLES in at least one org, or superadmin). A custom role
additionally requires READ on ROLES in **that role's own org** —
derived from the row, not from a header or URL kwarg. **Header:**
none.

A role that exists but sits in an org the caller cannot READ responds
`404 role_not_found` — identical to a genuinely missing id, so the
caller cannot probe for the existence of roles in orgs they can't see.
`PATCH` and `DELETE` answer the same way for the same role, so the
write endpoints never confirm an id this one denies (see
"Visibility vs. permission" below).

**Errors:** `404 role_not_found`.

---

## `POST /api/admin/roles/`

Create a custom role in an organization.

**Auth:** the door gate, plus CREATE on ROLES in the target org
(service-layer check) and the ceiling rule (below). **Header:** none —
the target org is `org_id` in the body.

**Body:**

```json
{
  "org_id": 1,
  "name": "Billing Manager",
  "description": "Manage billing and secrets",
  "permissions": [
    { "resource_type": "secrets", "actions": ["read", "use"] }
  ]
}
```

`name` is required: non-blank and 255 characters or fewer. A reserved
name, compared case-insensitively (`Superadmin` / `Org Admin` / `Member`
/ `Viewer` / `Editor`), is a `400 invalid` on `name`; the name of an
existing custom role in the same org, also case-insensitively, is
`400 role_name_conflict`. `description`
is optional, 1000 characters or fewer. `permissions` is a list of
`{resource_type, actions}`, where the `actions` key lists the
permissions; a permission outside that resource's `applicable_actions`
(from the catalog) fails validation; an entry with no permissions
stores nothing. Every permission needs `read` next to it: `["update"]`
alone is refused with an error whose `attr` is `permissions.<resource type>`.

The body may also carry `entity_permission_changes`,
`give_actions_everywhere` and `remove_actions_everywhere`; all are
described under `PATCH` below. Before the role exists, the items to
name in `entity_permission_changes` come from
`GET /api/admin/roles/entity-permissions/` (below).
`permissions` are the new role's future permissions: by themselves they
give the role nothing on the items that already exist. Send
`give_actions_everywhere` with them to cover the existing items. A new
item gets no rule and follows every role's future permissions.

**Response 201:** the created role, same shape as a list element.

**Errors:** `400` (field validation), `400 role_name_conflict`,
`403 permission_denied`, `403 org_membership_required`,
`403 organization_deactivated`, `403 permission_escalation_denied`,
`404 organization_not_found`.

Role writes need a user session: a USER API key may only read, and the
system key and plugin service accounts are refused.

---

## `POST /api/admin/roles/{id}/duplicate/`

Create a custom role with the access of another role.

**Auth:** READ on ROLES for the source role, CREATE on ROLES in the target
organization, and the ceiling rule for the whole copy. **Header:** none.

**Body:** `name` (required), `description`, `org_id` (left out: the source
role's organization; required for a built-in source).

In the source's organization the copy gets the future permissions and every
item rule, also rules on items the caller cannot view. In another
organization it gets the future permissions only. In the source's
organization the plugin permissions are copied too; a built-in source
gives the plugins' manifest defaults.

**Response 201:** the new role, same shape as a list element, plus
`entity_permissions_copied`: `false` only for a custom role copied into
another organization.

**Errors:** `400` (field validation, or a built-in source without `org_id`),
`400 role_name_conflict`, `403 permission_denied`,
`403 org_membership_required`, `403 organization_deactivated`,
`403 permission_escalation_denied`, `404 role_not_found`,
`404 organization_not_found`.

---

## `PATCH /api/admin/roles/{id}/`

Edit a custom role's `name`, `description`, `permissions`,
`entity_permission_changes`, `give_actions_everywhere` and/or
`remove_actions_everywhere` — any subset; omitted fields are left
untouched. Sending `permissions` is a **full replacement** of the
role's future permissions, not a merge: a resource type left out keeps
no permissions.

**`permissions` changes no existing item.** The future permissions are
what a new item gets. An item that had no rule of its own keeps the
permissions it had, through a rule the save writes; a rule is stored only
where an item's permissions differ from the future permissions. A caller
that wants every existing item changed sends
`give_actions_everywhere` or `remove_actions_everywhere` as well.

**Removing a future permission needs `keep_existing_item_actions`.** When
`permissions` removes a permission from `flows`, `agents`, `tools`,
`knowledge_sources`, `secrets` or `files`, the body must say what
happens to the existing items: `"keep_existing_item_actions": true`
keeps the permission on them (each gets a rule of its own), `false` removes
it from them too. Without the key the save answers `400` on
`permissions.flows` (the type concerned): "Removing a future flow permission needs
keep_existing_item_actions: true keeps the permission on existing items,
false removes it from them too." The key is not needed when the same
body removes those permissions with `remove_actions_everywhere` for every
kind of the type, when `permissions` only adds permissions,
when no item can hold the removed permission (`create` on flows), or on `POST`.
A script written for a release where a `permissions` change reached every
item adds the key (`false` for that result). See
[adr/0015-future-permissions-changes-keep-existing-items.md](adr/0015-future-permissions-changes-keep-existing-items.md).

```json
{
  "permissions": [
    { "resource_type": "flows", "actions": ["read"] }
  ],
  "keep_existing_item_actions": true,
  "entity_permission_changes": [
    { "entity_kind": "flow", "entity_id": 12, "actions": ["read", "update"] },
    { "entity_kind": "flow", "entity_id": 15, "actions": [] },
    { "entity_kind": "flow", "entity_id": 18, "actions": null }
  ],
  "give_actions_everywhere": [{ "entity_kind": "agent", "actions": ["read", "export"] }],
  "remove_actions_everywhere": [{ "entity_kind": "flow", "actions": ["export"] }]
}
```

- `entity_permission_changes` — sets or removes the role's own rule on
  single items. It decides only the items it lists and what sits inside
  a listed folder (a rule inside that now equals the folder is removed).
  `actions` lists the permissions of the
  whole rule: `[]` is a rule with no permissions (the item is hidden from
  the role), `null` resets the item to the future permissions as they are
  after the save (a file or folder: to what it inherits). Every permission
  needs `read` next to it, except `create` alone on a folder. `create`
  can be held by a rule on a folder only. An item is listed at most
  once, and one save lists at most 5000 changes. A rule whose permissions equal the future permissions is not stored.
  On a folder, `include_inside: true` also removes the rules inside it
  on items the caller can view, with `actions: null` or with a permission
  list (the folder then gets those permissions and those items follow it).
  An item in the recycle bin that would be restored into the folder is
  judged as if restored. The reset does not remove rules on items hidden
  from the caller; like any rule, one is dropped once it holds exactly
  what its item then inherits, which changes no permission.
- `give_actions_everywhere` — per `entity_kind`, the permissions to give to
  every stored item of the kind, items hidden from the caller and items
  in the recycle bin included. A permission an item cannot hold is skipped
  for that item (`create` reaches folders only). The list itself must
  hold `read` whenever it holds another permission (for files, `create`
  alone is allowed); this is checked on the request, never against the
  items. Refused for a built-in role. The ceiling applies per item.
- `remove_actions_everywhere` — per `entity_kind`, the permissions to take
  from every stored item of the kind, hidden ones and items in the
  recycle bin included. Removing `read` removes every permission; a folder
  keeps `create`. An item that
  `entity_permission_changes` lists keeps its own change, for both
  keys. So does every item the caller can view inside a folder listed with
  `include_inside`: it follows the folder. Each kind is listed at most once
  in either key, with at least one permission.

A refused change answers `400` with one error per resource type or item,
and nothing is saved, the name and description included. `attr` names the
place: `permissions.flows`, `entity_permission_changes.3` (the position in
the request), `give_actions_everywhere.0.actions`; `detail` is the reason. An
item that does not exist, is in the recycle bin, belongs to another
organization or is hidden from the caller is refused alike, as
`"Not found."`.

**Auth:** UPDATE on ROLES in the role's own org, plus the ceiling rule
for everything the save gives: `permissions`, rule changes and
`give_actions_everywhere`. Built-in roles always reject with
`403 built_in_role_immutable`, before any check of an organization.
**Header:** none.

A custom role the caller cannot see answers `404 role_not_found`, not
`403` — see "Visibility vs. permission" below.

**Errors:** `403 built_in_role_immutable`, `400` (field validation),
`400 role_name_conflict`, `403 permission_denied`,
`403 permission_escalation_denied`, `404 role_not_found`.

**`?dry_run=true`** — the whole save runs and is rolled back: nothing is
stored, the name and description included, and nothing is written to
the User Actions Audit. A dry run is refused with exactly the errors of the save. It
answers `200`:

```json
{
  "changed": true,
  "summary": [
    "Future flow permissions: − Export",
    "Existing flows keep their permissions."
  ]
}
```

`summary` has one line per change, for example
`Future flow permissions: + Edit` (a resource type without items is
named by its label: `LLM configs: + Edit`), `Flow "Refund bot": set to
no permissions`, `Flow "Old bot": reset to the future flow permissions`,
`File "hr": reset to what it inherits`, or `File "hr": 3 rules inside it
removed` for a folder reset with `include_inside` that leaves the folder
as it is. A change of the future permissions
alone adds "Existing flows keep their permissions."; the two "everywhere"
keys add one counted line per kind, for example "Removed Export from
12 flows and from some you don't have access to."; then come how many
items gain or lose each permission. Items the caller cannot view are never
named and never counted: a number covers only the items the caller can
view, and the rest is told as "some you don't have access to" ("Removed
Export from some flows you don't have access to." when every such item
is hidden). `changed` is also `true` for a new name or description alone,
which add no line.

---

## `GET /api/admin/roles/{id}/entity-permissions/`

The items of one kind with the role's permissions on each, for the role
editor. Query: `entity_kind` (required: `flow`, `agent`, `python_tool`,
`mcp_tool`, `knowledge_source` or `secret`), `search` (part of the
name), `page`, `page_size`, and for a built-in role `org_id`.

```json
{
  "count": 2, "next": null, "previous": null,
  "results": [
    { "entity_id": 12, "name": "Billing bot", "actions": ["read", "export"],
      "source": "default_actions", "editable_actions": ["read", "update"] },
    { "entity_id": 15, "name": "Refund bot", "actions": ["read", "update"],
      "source": "own", "editable_actions": ["read", "update", "delete"] }
  ],
  "own_rule_summary": {
    "rules": 1,
    "rules_with_action": { "read": 1, "update": 1 },
    "rules_without_action": { "delete": 1, "export": 1, "use": 1 },
    "has_items_without_rule": true
  }
}
```

- Which rows are listed is the caller's: only items the caller can
  view; never items in the recycle bin or shared built-in items.
- Rows come newest first: by creation time, then by id, both
  descending. An agent created before creation times were recorded
  has none and counts as the oldest.
- `actions` (the role's permissions on the item) and `source` are the
  role's. `source` is `own` only when the item's permissions differ from
  the future permissions, compared by value within the permissions the
  item can hold (the role editor marks it "Item-specific"); otherwise
  `default_actions`. A built-in role has no rules.
- `own_rule_summary` describes the whole kind, whatever the search. It
  is computed for the first page only and is `null` on later pages: `rules` is how many items the caller can view differ
  from the future permissions, `rules_with_action` how many of them hold
  each permission, `rules_without_action` how many can hold it and do not
  (a zero may be left out), and `has_items_without_rule` whether any
  viewable item does not differ. The role editor computes the state
  of its top row from it.
- `editable_actions` — the permissions the caller may turn on in an own
  rule of the item: their own permissions on it, within what a rule there
  may hold. Empty for a built-in role.
- A custom role is listed in its own organization. A built-in role
  belongs to none, so `org_id` is required and the caller needs ROLES
  READ there. A USER API key always reads in its own organization.

## `GET /api/admin/roles/{id}/entity-permissions/files/`

One folder of the file tree: the files and folders directly in
`parent_path` (as storage holds it: no leading `/`, a folder ends with
`/`; empty or left out for the root), folders first. Not paginated; a folder that does not exist
answers `200` with no rows; one the caller cannot view lists only the items directly
in it that they can view.

With `search` instead of `parent_path` it searches the whole tree of
the organization: a case-insensitive match on the name, only items
the caller can view, the first 50 matches by path. `results` then
holds each match and every folder above it that the caller can view,
each once, as full rows; `more_matches` is `true` when more than 50
matched (always `false` without `search`). `search` together with a
non-empty `parent_path` is a `400` on `search`. The response also
carries `own_rule_summary` as above; for files
`has_items_without_rule` is about top-level items.
Each row has the fields above plus `path`, `item_type` (`file` /
`folder`), `inherited_from`, `items_inside_differ` and `own_rules_inside`:

- `source` `own` — the item's permissions differ from what it inherits.
  `inherited` — it takes the permissions of the nearest folder above it
  that has a rule; `inherited_from` is that folder's path (else
  `null`). `default_actions` — it has the role's future permissions.
- `items_inside_differ` — a folder holds at least one item the caller
  can view whose own rule gives other permissions than the folder has.
  Rules on items hidden from the caller never set it.
- `own_rules_inside` — how many own rules the role has on stored items
  inside a folder that the caller can view: what a reset with
  `include_inside` removes there besides the folder's own rule. Rules on
  items the caller cannot view are not counted, and the reset does not
  remove them. Rules on items in the recycle bin are not counted either, though
  the reset removes those the caller could view once restored. `0` for a
  file.
- `create` appears on folder rows only.

**Auth (both):** READ on ROLES in the role's organization (or in
`org_id` for a built-in role). **Header:** none.

**Errors (both):** `400` (field validation: unknown `entity_kind`,
`file` on the first endpoint, `parent_path` starting with `/`, a
built-in role without `org_id`), `403 permission_denied` (ROLES READ in
no organization), `404 role_not_found`, `404 organization_not_found`
(a built-in role read in an organization the caller cannot read).

---

## `GET /api/admin/roles/entity-permissions/`

The items of an organization for a role that is being created, so the
create dialog can show them and send item changes in
`entity_permission_changes` of `POST /api/admin/roles/`. Same as the
role variant above, without a role:

- `GET /api/admin/roles/entity-permissions/?org_id=&entity_kind=&search=&page=&page_size=`
  — query and response as `GET /api/admin/roles/{id}/entity-permissions/`.
- `GET /api/admin/roles/entity-permissions/files/?org_id=&parent_path=`
  (or `&search=`) — query and response as
  `GET /api/admin/roles/{id}/entity-permissions/files/`.

`org_id` — the organization the role is created in; required with a
JWT. A USER API key lists its own organization's items, whatever
`org_id` names.

The role does not exist yet, so it holds nothing: every row has
`actions: []` and `source: "default_actions"`; a file row also has
`inherited_from: null`, `items_inside_differ: false` and
`own_rules_inside: 0`, and `own_rule_summary` counts no rules.
`editable_actions` is the caller's own permissions on the item, as in
the role variant. Which rows are listed is the caller's: only items the
caller can view; items hidden from the caller are never named or
counted.

**Auth (both):** CREATE on ROLES in `org_id`, as creating the role
needs. **Header:** none.

**Errors (both):** `400` (field validation, a missing `org_id` with a
JWT included), `403 permission_denied` (ROLES CREATE in no organization),
`404 organization_not_found` (an organization where the caller cannot
create roles, answered like a missing one).

---

## `DELETE /api/admin/roles/{id}/`

Delete a custom role. Every member currently on the role is
reassigned to the built-in **Viewer** role first — deleting a role
never evicts a member from the organization.

**Auth:** DELETE on ROLES in the role's own org. Built-in roles always
reject with `403 built_in_role_immutable`. A custom role the caller
cannot see answers `404 role_not_found` — see "Visibility vs.
permission" below. **Header:** none.

A caller **cannot delete a role they themselves hold** → `403
cannot_delete_own_role`. The delete reassigns every holder to Viewer, so
it would demote the caller mid-request and can leave an organization with
nobody able to manage roles. The same refusal applies to `?dry_run=true`,
so the preview never promises a delete the real call would reject. Another
admin, or a superadmin, deletes the role instead — and note the holder
cannot re-role themselves out of it either (`cannot_modify_self_membership`).
Disable the Delete action on a role the current user holds rather than
relying on the error.

**`?dry_run=true`** — preview only, no mutation:

```json
{
  "role_id": 5,
  "assigned_count": 2,
  "affected_users": [
    { "user_id": 9, "email": "a@acme.test", "display_name": "A" },
    { "user_id": 10, "email": "b@acme.test", "display_name": "B" }
  ]
}
```

**Without `dry_run`** — deletes the role and performs the reassignment:

```json
{ "reassigned_count": 2 }
```

**Errors:** `403 built_in_role_immutable`, `403 permission_denied`,
`403 cannot_delete_own_role`, `403 permission_escalation_denied` (the role
has holders and Viewer gives more than the caller holds), `404
role_not_found`; here and on `PATCH`, `400` for a blank, repeated or
non-boolean `dry_run`.

---


## Visibility vs. permission (404 vs. 403)

Every role endpoint answers two separate questions in order, and the
distinction is what decides the status code:

1. **Can the caller see this role at all?** If not → `404
   role_not_found`.
2. **Do they hold the permission the request needs?** If not → `403
   permission_denied`.

A custom role is **visible** to a caller who is a member of its
organization and holds, in that organization, either `roles` `read`
**or** the permission the request needs. Everything else — a missing id,
a role in an organization the caller does not belong
to, and a role in an organization where the caller holds no relevant
`roles` permission — is `404 role_not_found`, indistinguishable by
design. (A non-integer id matches no route, so it is a plain 404
without that code.)

The practical consequences:

| Caller, relative to the role's organization | `GET` | `PATCH` / `DELETE` |
|---|---|---|
| Not a member | 404 | 404 |
| Member, no `roles` permission at all | 404 | 404 |
| Member with `read`, without `update`/`delete` | 200 | 403 |
| Member with `update`/`delete`, without `read` | 404 | 200 |
| Member with both | 200 | 200 |
| Superadmin | 200 | 200 |

The property that matters: **a 403 is only ever returned for a role the
caller can already see.** A write endpoint therefore never confirms an
id that `GET` reports as missing, which is what the first two rows
guarantee.

The fourth row is the one place `GET` and the write endpoints differ.
Visibility is "read **or** the permission" rather than "read". Since every
permission now needs `read` next to it, a role holding `roles` `update` or
`delete` without `read` cannot be saved, and migration
`rbac/0022` adds `read` to every stored role that had one; the row
stays only as a description of the rule.

Built-in roles are visible to every caller who clears the door gate,
so `PATCH`/`DELETE` on one always answers `403
built_in_role_immutable` — that check runs before any organization
check.

The same rule applies on `/api/admin/memberships/`,
`/api/admin/organizations/` and `/api/admin/api-keys/`; see
[user_management.md](user_management.md),
[organization_management.md](organization_management.md) and
[api_keys.md](api_keys.md).

---

## The ceiling rule

**You cannot grant authority you do not hold.** The rule applies wherever
permissions are handed out:

| Where | What is compared |
|---|---|
| `POST` / `PATCH` `/api/admin/roles/` | the `permissions[]` being written into the role |
| `POST` `/api/admin/roles/{id}/duplicate/` | the whole copy |
| `POST` / `PATCH` `/api/admin/memberships/` | the permissions the assigned role grants |
| `DELETE` `/api/admin/roles/{id}/` of a role with holders, `?dry_run=true` included | the permissions of Viewer, which the holders get |

A grant is allowed when **every permission it carries, on every resource type, is
within the caller's own permissions in that organization**. Equality is allowed
— an Org Admin can assign Org Admin. Exceeding it on any single resource is
`403 permission_escalation_denied`. **Superadmin bypasses.**

On the six resource types with item rules the comparison is **per item**. A role
save checks only what it adds: every permission the role gains on an item must be
held by the caller on that item. Widening the future permissions reaches no existing
item, so it needs the permission in the caller's own future permissions. For
files it also needs the permission at every file rule of the caller. `give_actions_everywhere` needs the permission on
every item it reaches, items hidden from the caller included (they are checked, and never named or counted in the answer). Removing is always
allowed. An assignment compares the whole
role per item and on future items. See
[adr/0007-escalation-ceiling-per-item.md](adr/0007-escalation-ceiling-per-item.md).

The rule **never looks at whether the role is built-in**. Promoting someone to
the built-in Org Admin and assigning a custom role that exceeds you are refused
identically. Built-in roles cannot be authored at all (see immutability below),
so for them only the assignment side applies.

Only bits the catalog can grant **on that resource** (its `applicable_actions`)
are compared. A bit that is not a permission of its resource grants nothing, so it
is ignored here rather than allowed to refuse a legitimate grant. Built-in roles
cannot hold such bits: `rbac/access/builtin_roles.json` accepts only grantable
permissions.

**Consequence worth planning for.** A role holding only `memberships` and
`roles` can assign **nothing**: every built-in grants workspace permissions such
a role does not hold, so the ceiling refuses all of them. A role that must
onboard people has to hold the permissions it hands out — typically the `read`
permission on the workspace resources — or be Org Admin.

### Listing only what you can assign

```
GET /api/admin/roles/?assignable_org_ids=10
GET /api/admin/roles/?assignable_org_ids=10,20
```

Comma-separated org ids, parsed exactly like `?org_ids=`. The response shape is
**identical** to the unfiltered call (`count` / `next` / `previous` / `results`
/ `built_in_roles`); only the rows narrow. Use it to populate a role picker.
The filter compares future permissions only: a listed role can still be refused with
`403 permission_escalation_denied` when it holds a permission on a single item that
the caller lacks.

- Omitting the parameter filters nothing — that is the roles **management** list,
  where `ROLES.read` means "see roles", not "see roles I may assign".
- `assignable_org_ids` also defines the org scope, so it supersedes `?org_ids=`
  when both are sent.
- Custom roles are compared against **their own** organization.
- `built_in_roles` is one global list, so a built-in is included when it is
  listed for **at least one** requested org. Query per org to know for which one.
- The global **Superadmin** role is never included: it is not an assignable
  membership role at all.
- Superadmin callers get no filtering.
- A malformed value → `400 org_context_required`; an org the caller cannot read
  roles in → `403` for the whole request, the same fail-loud as `?org_ids=`.

---

## Built-in immutability

Built-in roles (`is_built_in: true`) can never be edited or deleted —
not even by superadmin. `PATCH` and `DELETE` on
`/api/admin/roles/{id}/` both check this before any check of an
organization:

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "built_in_role_immutable",
      "detail": "Built-in roles cannot be edited or deleted.",
      "attr": null,
      "context": null
    }
  ]
}
```

The FE should disable Edit / Delete buttons on rows where
`is_built_in: true` rather than relying on the error envelope.

Built-in roles are defined by the deployment, not through the API: their
descriptions and permissions are declared in
`src/django_app/rbac/access/builtin_roles.json` and applied on every backend
start (`manage.py seed_builtin_roles`). A change to a built-in role ships as a
change to that file — see [DEV_rbac_backend_guide.md](DEV_rbac_backend_guide.md)
§2.2.

---

## Common error envelopes

### `400 org_context_required`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "org_context_required",
      "detail": "X-Organization-Id header is required for this endpoint.",
      "attr": null,
      "context": null
    }
  ]
}
```

Active-context endpoint called without the header, or with a value
that is not an integer.

### `403 org_membership_required`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "org_membership_required",
      "detail": "You are not a member of this organization.",
      "attr": null,
      "context": null
    }
  ]
}
```

Caller is authenticated but is not a member of the org pointed to by
the header (and is not superadmin). The FE shows the message, reloads
the profile and switches to another available org.

### `403 organization_deactivated`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "organization_deactivated",
      "detail": "This organization has been deactivated.",
      "attr": null,
      "context": null
    }
  ]
}
```

Caller is a member of the organization the request names (in the
header, or as `org_id` in the body) or is superadmin, but the org is
deactivated. A non-member gets `org_membership_required` instead. FE reloads the profile and switches
to another available org.

### `403 permission_denied`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "permission_denied",
      "detail": "You do not have permission to perform this action.",
      "attr": null,
      "context": null
    }
  ]
}
```

Caller does not hold the required (resource_type, permission) tuple where
it is required. On a detail route this means the caller can **see** the
role — they hold `roles` `read` in its org — but lacks the permission; a
role they cannot see answers `404 role_not_found` instead. The roles
door gate also raises this for a caller holding the permission in no
organization at all, and `?org_ids=` raises it for a forbidden org id.

### `403 permission_escalation_denied`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "permission_escalation_denied",
      "detail": "You cannot grant permissions you do not have in this organization.",
      "attr": null,
      "context": { "denied_entities": [], "has_hidden_denied_entities": false, "more_denied_count": 0 }
    }
  ]
}
```

The **ceiling rule**. Raised by role create and edit (what the save gives), role
duplicate (the whole copy), membership create and edit (the whole role), and the delete
of a role that has holders, `?dry_run=true` included (they move to Viewer). When the
refusal is about items, `detail` and `context` name at most 20 the caller can view.

Superadmin bypasses it. See "The ceiling rule" above.

### `403 cannot_delete_own_role`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "cannot_delete_own_role",
      "detail": "You cannot delete the role you currently hold.",
      "attr": null,
      "context": null
    }
  ]
}
```

Raised by `DELETE /api/admin/roles/{id}/` — with or without
`?dry_run=true` — when the caller holds the role being deleted. Deleting a
role reassigns its holders to Viewer, so this would demote the caller.
Superadmins never hit it: they hold no membership rows.

### `400 role_name_conflict`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "role_name_conflict",
      "detail": "A role with this name already exists in this organization.",
      "attr": null,
      "context": null
    }
  ]
}
```

Raised by `POST` / `PATCH` on `/api/admin/roles/` when `name` collides
case-insensitively with an existing custom role in the same org (a
reserved name is a `400 invalid` on `name` instead). The caller renames; names are never silently
overwritten.

### `404 role_not_found`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "role_not_found",
      "detail": "Role not found.",
      "attr": null,
      "context": null
    }
  ]
}
```

Returned for a genuinely missing role id and a role
the caller cannot see — a role in an org they do not belong to, or one
in an org where they hold neither `roles` `read` nor the permission the
request needs. These are indistinguishable by design; see
"Visibility vs. permission".

### `404 organization_not_found`

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "organization_not_found",
      "detail": "Organization not found.",
      "attr": null,
      "context": null
    }
  ]
}
```

---

## FE matrix rendering

Combine the catalog (column headers + valid cells per row) with a role
response (checked cells):

```js
function renderRoleMatrix(catalog, role) {
  const rolePerms = indexBy(role.permissions, "resource_type");

  return catalog.resource_types.map(rt => {
    const granted = new Set(rolePerms[rt.code]?.actions ?? []);
    const applicable = new Set(rt.applicable_actions);

    return {
      label: rt.label,
      group: rt.group,
      cells: catalog.actions.map(action => {
        if (!applicable.has(action.code)) return { kind: "na" };          // render —
        return { kind: "cell", checked: granted.has(action.code) };
      }),
    };
  });
}
```

Special cases handled outside this loop:

- `role.name === "Superadmin"` → render every applicable cell as
  checked, ignore `permissions[]`.
- `permissions === "*"` on `/api/permissions/me/` → same wildcard
  treatment for the permission-gating layer.

When the user checks a cell, read its suggestions off the same catalog row:

```js
function suggestionsFor(catalog, resourceCode, action, checkedCells) {
  const rt = catalog.resource_types.find(r => r.code === resourceCode);
  return (rt.recommended_with[action] ?? [])
    .filter(c => !checkedCells.has(`${c.resource_type}:${c.action}`));
}
```

Highlight what comes back, or offer to check it. Accepting a suggestion is
itself a checked cell, so calling `suggestionsFor` again on that cell walks
the next step of the chain.

---

## FE bootstrap flow

1. On login, call `GET /api/profile/` (no header). Read `memberships[]`.
2. Pick an active org (or restore last choice from local state).
3. Set `X-Organization-Id: <id>` on the HTTP interceptor as a default
   header for every subsequent request.
4. Refetch `GET /api/profile/` with the header. The response now
   embeds `active_organization_id` + `active_permissions` — cache them
   in FE state.
5. On org switch: update the header, refetch `/api/profile/`, replace
   cached state.
6. On mid-session `403 org_membership_required` (membership removed) or
   `403 organization_deactivated` (org deactivated): show the message,
   reload the profile and switch to another available org.

---

## Edge cases

| Scenario | Response | FE handling |
|---|---|---|
| Header missing on active-context endpoint | `400 org_context_required` | Treat as bug — interceptor must always set the header after login. |
| Header value is `"abc"` or empty | `400 org_context_required` | Treat as bug — sanitize before send. |
| Header points to org caller isn't a member of | `403 org_membership_required` | Show the message, reload the profile and switch to another available org. |
| Header points to deactivated org (caller is a member, or superadmin) | `403 organization_deactivated` | Reload the profile and switch to another available org. The org is filtered from `memberships[]` on `/api/profile/` so it won't be re-suggested. A non-member gets `org_membership_required` instead. |
| Header missing on `/api/profile/` | `200` with both active fields `null` | Show org picker; do not gate UI yet. |
| Header malformed on `/api/profile/` | `200` with both active fields `null` (soft-fail) | Same as above. |
| Zero-membership user calls `/api/profile/` | `200` with `memberships: []` and both active fields `null` | Show "ask an admin to invite you" empty state. |
| Superadmin sets header to any active org (member or not) | `200` — superadmin bypasses membership check | No special handling. |

---

## Running flows: `use` on `flows`

On `flows`, `use` (bit 64) means running: starting and stopping runs and writing trigger
nodes. It is separate from `read`: a role can see a flow without being able to start it.
(`use` is also a permission of `secrets` and `chats`, with a different meaning on each — see
`DEV_rbac_backend_guide.md` §2.1.)

| What | Needs |
|---|---|
| `POST /api/run-session/` | `flows:use` on the flow |
| `POST /api/run-session/test/` (test-run from a trigger node) | `flows:update` **and** `flows:use` on the node's flow |
| `POST /api/sessions/{id}/stop/` | `flows:use` on the session's flow |
| `POST /api/run-python-code/` running code a trigger node owns — `target.type` of a trigger node (`webhook_trigger_node`), or a `python_code_id` held by a trigger node | Edit **and** Run on the node's flow. Code of any other node: Edit on its flow. Code of a Python tool: Edit on the tool, besides Edit on flows for the type |
| Create or edit a webhook, Telegram or schedule trigger node — `POST /api/graphs/{id}/save/` with a non-empty `webhook_trigger_node_list`, `telegram_trigger_node_list` or `schedule_trigger_node_list` (a position-only change counts), and `create` / `update` / `partial_update` on `/api/{webhook,telegram,schedule}-trigger-nodes/` plus `register-webhook` on Telegram trigger nodes | Run (`use`) on the node's flow, in addition to Edit on it; moving a node to another flow needs both on that flow too |
| Update a webhook trigger (`PUT` / `PATCH /api/webhook-triggers/{id}/`) that a live webhook or Telegram trigger node is attached to — its auth, path or Online switch decides whether those nodes receive deliveries | Run on every flow holding such a node, all or nothing, in addition to `webhooks:update`; a trigger with no attached node needs `webhooks:update` only, and creating or deleting a trigger needs no Run |
| `POST /api/webhook-triggers/{id}/stop-legacy-url/`, and restoring a webhook trigger from the recycle bin | Run on every flow holding such a node, as for updating the trigger |
| `PUT /api/secrets/{id}/value/` | Edit on the secret, and Run on every flow whose trigger nodes authenticate with it |
| `GET /api/webhook-triggers/{id}/flows/` — which flows hold a live webhook or Telegram trigger node on the trigger, so the UI can warn before an edit that would need Run on them. Returns `{"flow_count": <int>, "flows": [{"id", "name"}]}`: every such flow counted once, at most 50 listed by name | `webhooks:read`. Every listed flow shows its name; `id` is `null` for a flow the caller cannot view |

Deleting a trigger node, and saving a flow without touching a trigger node, need
only Edit on the flow. A trigger node starts runs by itself, which is why writing one
is gated like running the flow. Trigger-node writes refused for a missing Run answer
with the per-item refusal body, under their own code:

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "trigger_nodes_require_use_permission",
      "detail": "Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or editing them requires the Run permission on their flows. You can't use the flow \"Support bot\": your role does not have Use on it.",
      "attr": null,
      "context": {
        "denied_entities": [{"entity_type": "flow", "id": 7, "name": "Support bot", "action": "use"}],
        "has_hidden_denied_entities": false,
        "more_denied_count": 0
      }
    }
  ]
}
```

and write nothing. Flows the caller cannot view are neither named nor counted:
`has_hidden_denied_entities` is `true` when the refusal also affects one (a webhook
trigger used by such a flow). The sentence then adds "It also affects some items you
don't have access to." after the named flows, or, when no flow can be named, ends with
"You can't do this: it affects some items you don't have access to."; at most 20 viewable
flows are named and the rest counted in `more_denied_count`.

On run-session, test-run, stop and run-python-code, a flow the caller cannot view is
answered like a missing one (`404`; run-python-code: `400` on the id field). When the
caller can view it but lacks the permission, the answer is `403 entity_permission_denied`,
naming the flow (or the tool, for a tool's code). Test-run and run-python-code first ask
the permission on the type, and answer `403 permission_denied` when the role holds it on
no flow.

Copying, importing or restoring a flow that holds a trigger node also needs Run,
because the recreated trigger nodes are live at once. Trigger nodes that land in a
flow that exists ask Run on that flow; a flow the operation creates has no permissions of
its own yet, so it asks Run in the role's future flow permissions:

| What | Refused when the source has a trigger node and the caller lacks |
|---|---|
| `POST /api/graphs/{id}/copy/` | Run in the future flow permissions |
| `POST /api/graphs/import/` | for each flow of the file (subflows included) that holds a trigger node: Run on the flow it replaces (`replace_existing`), else Run in the future flow permissions |
| `POST /api/graphs/{id}/partial-import/` | Run on the target flow (the target flow's own trigger nodes don't count) |
| `POST /api/graph-versions/{id}/create-graph/` | Run in the future flow permissions |
| `POST /api/graph-versions/{id}/restore/` | Run on the version's flow |
| `POST /api/graphs/{id}/restore/` (recycle bin) | Run on the binned flow. A bulk restore reports the flow as failed instead of answering 403 |

Each of these answers, and writes nothing:

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "flow_with_trigger_nodes_requires_use_permission",
      "detail": "This flow contains trigger nodes (webhook, Telegram, schedule). Copying, importing or restoring it requires the Run permission on flows.",
      "attr": null,
      "context": null
    }
  ]
}
```

A different code from `trigger_nodes_require_use_permission`, so a client can tell a
refused copy, import or restore from a refused trigger-node edit. Without trigger
nodes, or with `flows:use`, this check never refuses; restoring a snapshot that
has no trigger nodes needs no `flows:use` even when it removes the flow's current
ones. Another organization's flow or version is still a 404.

The same operations, and copying or importing a Python tool, also need `secrets:use` when
they bring in code that declares secrets: 403
`code_with_secrets_requires_secrets_use_permission`.

Built-in roles: Org Admin and Member hold `flows:use`; Viewer is read-only and does
not, so a Viewer cannot run or stop flows. On upgrade, migration
`rbac/0007_flows_use_permission` grants `flows:use` to every custom role that already
held `flows:read`, so no custom role loses the ability to run flows it had. Built-in
roles are not touched by the migration; the built-in role seeder applies the change.

---

## Resource scoping coverage

Every workspace/config resource is scoped to the active org and gated by its `resource_type`.
Three cases differ from plain org ownership:

- **Hybrid (built-in + custom).** Custom **models** (`llm-models`, `embedding-models` via
  `is_custom`) and **python-code tools** (`python-code-tool` via `built_in`) show *built-ins to every org* + *that org's custom rows*.
  Creating one through the API always makes it the org's custom row (never a global built-in).
- **Global registry, superadmin-only writes.** `providers` is readable by any authenticated
  user but writable only by a superadmin from a signed-in session (an API key cannot write
  it). Cross-org file `move`/`copy` is likewise superadmin-only.
- **One row per organization.** Default models (`default-models`) belong to each organization.
  `GET /api/default-models/` returns the active organization's row to any member of that
  organization; a plugin's service account needs `LLM_CONFIGS` `READ`.
  `PUT /api/default-models/` changes that row and requires `LLM_CONFIGS` `UPDATE` in the active
  organization.

| Resource type | Endpoints (examples) | Member | Org Admin |
|---|---|---|---|
| FLOWS | graphs, nodes, sessions, **labels** | C R U Use | C R U D E Use |
| WEBHOOKS | webhook-triggers | C R U D | C R U D |
| AGENTS | agent-definitions, realtime-agent-definitions | C R U | C R U D E |
| TOOLS | python-code-tool(-configs), mcp-tools | C R U E | C R U D E |
| KNOWLEDGE_SOURCES | source-collections, documents, naive-rag, graph-rag, indexing | **R** | C R U D E |
| LLM_CONFIGS | llm/embedding/realtime configs **and custom models** | **R** | C R U D |
| FILES | storage | C R U E | C R U D E |
| API_KEYS † | admin/api-keys | — | R D |

**A flow's nodes, edges and notes need `flows:update` for every write.** Creating,
editing or deleting one through its own endpoint (`/api/pythonnodes/`, `/api/edges/`,
`/api/graph-notes/`, `/api/webhook-trigger-nodes/`, …) edits the flow, so it needs
`flows:update`, the same as the bulk save (`POST /api/graphs/{id}/save/`). `flows:create`
and `flows:delete` gate creating and deleting the flow itself, not its content. Reads need
`flows:read`.

† `API_KEYS` is cross-org rather than active-org scoped — it is governed by `?org_ids=` against
each key's own organization, not the `X-Organization-Id` header. See
[api_keys.md](api_keys.md).

**Cross-org references are rejected** like a non-existent pk (`400 Invalid pk … does not exist`): a
write in org A cannot attach org B's tool (`tool_ids`), knowledge collection, rag, or LLM/embedding
config.

**The dashboard is organization-wide.** The `/api/dashboard/` endpoints need `dashboard:read`
and apply no item rule. A role that holds the Dashboard permission sees every flow of the
organization by name, with its run numbers, and the organization's totals: how many knowledge
sources, agents, tools and files it has, and what indexing its knowledge sources used. This
includes items the role cannot view. For example, a role with View on one flow only, and the
Dashboard permission, still sees every flow's name and run numbers on the dashboard. Give the
Dashboard permission only to roles that may see all of that.

**Runtime records:** `python-code-result` and `realtime-session-items` are scoped to the active
org. A result needs `flows:read` and is read only by whoever started the run; a session item needs
`voice:read` and View on the agent of its conversation. The internal callbacks of the run and voice services
(for example subflow dispatch, session pause and chat end) are not gated by a role: they accept
only the SYSTEM API key.

---

## Release notes — access widened on upgrade

This release checks many writes per item and changes the permission some of them need.
Changing an item that already exists needs **Edit** rather than Create or Delete. A copy
needs **View** on what it copies and Create where the copy goes; it never needs Export,
because the copy stays in the organization. An item that belongs to an agent follows that agent.
Referencing another item needs the permission that referencing that kind of item requires.

| Write or read | Needed before | Needs now |
|---|---|---|
| Delete a flow's version | Delete on flows | Edit on flows |
| Save a version of a flow | Create on flows | Edit on that flow |
| Create or delete the realtime part of an agent | Create / Delete on agents | Edit on agents |
| Add documents (upload, import), create or update a RAG, initialize its configurations, delete any of them | Create / Delete on knowledge sources | Edit on knowledge sources |
| Copy a flow, agent, tool or knowledge source, or create a flow from a version | Create on its type | Create on its type and View on the source |
| Copy documents into a knowledge source | Create on knowledge sources | Edit on the target and View on the documents |
| Copy a file or folder | Edit on files | View on what is copied (a folder is copied with only what the caller can view in it) and Create in the destination folder |
| Move a file or folder, or rename it into another folder | Edit on files | Edit on files and Create in the destination folder |
| Import files from storage into a knowledge source | View on files | Export on each file |
| Read a realtime chat or conversation recording | View on voice | View on voice and View on its agent |
| Delete a realtime chat or conversation recording | Delete on voice | Edit on voice and Edit on its agent |
| Read a voice channel or surface that answers as an agent | View on voice / surfaces | also View on that agent |
| Write or restore such a channel or surface | the permission on voice / surfaces | also Edit on that agent |
| Reference an item from a flow being edited or copied (agent, tool, knowledge source, file; a flow as a subflow) | nothing on the referenced item | View on it; Run on a subflow |
| Reference an item from a surface being written, or from an agent's surfaces when the agent is copied (tool, knowledge source, file) | nothing on the referenced item | View on it |

Writing a reference to a secret is unchanged: it needed Use on secrets before and still
does.

**A deliberate narrowing:** copying an MCP tool that holds an auth secret now needs Use
on that secret. Before, the copy needed only Create on tools. The copy is a new tool that
references the secret, and creating a new reference to a secret always needs Use on it.
The migration does not grant Use on secrets for this, because Use lets a role use every
secret of the organization. A role that copies such tools needs Use on secrets, or an
own rule giving Use on that secret.

To keep every custom role able to do what it could do before, migration
`rbac/0023_role_access_compensation` widens every **custom** role on upgrade:

| A custom role that holds | Gains |
|---|---|
| Delete or Create on flows | Edit on flows |
| Create or Delete on agents or knowledge sources | Edit on that type |
| Edit on files | Create on files |
| View on files and any of Create, Edit or Delete on knowledge sources | Export on files |
| Delete on voice | Edit on voice |
| View on voice, or View on surfaces | View on agents |
| Create, Edit or Delete on voice, or on surfaces | Edit on agents |
| Edit or Create on flows | Run on flows; View on agents, tools, knowledge sources and files |
| Create or Edit on surfaces, or Create on agents | View on tools, knowledge sources and files |

Every added permission comes with View on its type, because every permission requires View. A
role with no row for a type gets one that holds only the added permissions. Each rule looks
only at what the role held before the upgrade, so a permission the migration adds does not
lead to further additions. For example, a role that could only delete flows gains Edit on
flows for version deletes. It does not gain what editing a flow references needs (Run on
flows, View on agents and the rest), because it could not edit flows before.

**Scripts that edit roles.** `permissions` changes new items only. A `PATCH` that removes
a permission from a type with item rules needs `keep_existing_item_actions`, else it
answers `400`. One that adds permissions reaches existing items only with
`give_actions_everywhere`. Every permission needs `read` next to it.

**This grants more than strictly needed, on purpose.** The affected roles are custom
roles that hold any of the permissions in the left column. An added permission is a
future permission, so it applies to every item of its type that has no own rule, not only to the
items the old permission was used on. For example, a role that could only delete flows can
now edit every flow. A role that could edit flows can now run every flow,
because a flow used as a subflow needs Run. A role that could only delete voice chats
can now edit every agent. Administrators who want a role narrower can remove the permissions
afterwards: with the top row of the role editor for existing and new items alike, or with
the row "Future … permissions" for new ones only. The migration never removes a permission and does not change own rules on
single items. Every widened role is logged as a warning (`Access kept on upgrade:
added=…`) with its role and organization, so it can be reviewed. Built-in roles are not
touched by the migration; the built-in role seeder keeps them current.
