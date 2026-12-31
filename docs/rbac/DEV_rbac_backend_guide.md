# RBAC Backend Developer Guide

Consolidated reference for how the EpicStaff RBAC system works end to end and — most
importantly — **what you must do to cover a new endpoint, model, or feature with RBAC**.
Everything described here is actual runtime behavior of the `django_app` service.

Related focused docs: [auth_endpoints.md](auth_endpoints.md),
[roles_and_permissions.md](roles_and_permissions.md), [organization_scoping.md](organization_scoping.md),
[organization_management.md](organization_management.md), [user_management.md](user_management.md),
[user_profile.md](user_profile.md), [password_recovery.md](password_recovery.md), [sse_auth.md](sse_auth.md).

---

## 1. Mental model

Every request passes through five independent layers. When you build a new endpoint you
must decide, for each layer, which mechanism applies:

```
┌────────────────────────────────────────────────────────────────────────┐
│ 1. AUTHENTICATION   Who is calling?                                    │
│    JwtAuthentication + ApiKeyAuthentication (global defaults)          │
│    → request.user                                                      │
├────────────────────────────────────────────────────────────────────────┤
│ 2. ORG CONTEXT      Which organization is the caller working in?       │
│    OrgContextService: URL kwarg `org_id` > `X-Organization-Id` header  │
│    Validates membership (superadmin bypasses membership, not existence)│
├────────────────────────────────────────────────────────────────────────┤
│ 3. VERB GATE        Does this role hold this permission on this        │
│    resource type? HasOrgPermission / assert_org_permission             │
│    (resource_type × permission bit vs. the role's bitmask)   → 403     │
│    For a type with item rules: "on at least one item"                  │
├────────────────────────────────────────────────────────────────────────┤
│ 4. ROW SCOPE        Which rows may the caller see/touch?               │
│    OrgScoped*Mixin queryset filters + OrgScoped/OrgVisible PK fields   │
│    Cross-org rows behave as nonexistent               → 404 / 400      │
├────────────────────────────────────────────────────────────────────────┤
│ 5. ITEM RULES       May this role do this on THIS item? (§6A)          │
│    Flows, agents, tools, knowledge sources, secrets, files             │
│    Hidden item → 404 / 400; viewable without the permission → 403      │
└────────────────────────────────────────────────────────────────────────┘
```

Two invariants shape everything:

- **Superadmin bypass** happens inside `PermissionResolver` and `OrgContextService` —
  views and services never special-case `is_superadmin` themselves (except endpoints that
  are architecturally superadmin-only and use `IsSuperadmin`).
- **No existence leaks.** A row in another org must be indistinguishable from a missing
  row: detail lookups → 404, FK references in writes → the standard
  `Invalid pk "N" - object does not exist` 400.

---

## 2. Data model

Every RBAC model except `User` lives in `rbac/models/` (the `rbac` Django app). All RBAC
business logic — access control, governance, identity, profile, scoping, validation —
lives under `src/django_app/rbac/`; see §10 for the full file index.

| Model | Table | File (`src/django_app/...`) | Purpose |
|---|---|---|---|
| `User` | `rbac_user` | `tables/models/user.py` (stays in `tables` — see note below) | Custom `AUTH_USER_MODEL` (`tables.User`). Email login, `display_name`, `avatar`, global `is_superadmin`, `is_active`. No username/is_staff; Django admin is removed. |
| `Organization` | `rbac_organization` | `rbac/models/organization.py` | Tenant. `name` (case-insensitive unique via `LOWER(name)` index), `is_active` (soft deactivation), `is_default` (partial unique constraint — at most one default org). |
| `OrganizationConfig` | `rbac_organization_config` | `rbac/models/organization_config.py` | One-to-one settings row of an organization (audit visibility and retention, spend limits, dashboard schedule). |
| `OrganizationUser` | `rbac_organization_user` | `rbac/models/organization_user.py` | Membership: (`user`, `org`) unique, carries exactly one `role`. Deleting the row revokes access. |
| `Role` | `rbac_role` | `rbac/models/role.py` | `is_built_in=True, org=NULL` for the four built-ins (immutable); custom roles carry `org`. |
| `RolePermission` | `rbac_role_permission` | `rbac/models/role.py` | One row per (role, resource_type). `permissions` is the bitmask for future items; `allowed_permissions` is computed from it and the role's item rules, and is what the verb gate reads (§6A). |
| `Role<Kind>EntityPermission` | `rbac_role_<kind>_entity_permission` | `rbac/models/entity_permission.py` | A role's rule on one item: seven tables, one per kind of item, on the abstract `RoleEntityPermissionBase`. |
| `ApiKey` | `rbac_apikey` | `rbac/models/api_key.py` | Service-to-service auth. Stores a plain SHA-256 hash + 12-char `es-` prefix; `key_type` is `system` or `user`. System keys (no owner, no org) resolve to `SystemServicePrincipal` (superadmin-equivalent); user keys resolve to their owning user and are bound to one org (`org` FK, `CASCADE`; required for `user` keys by the `api_key_type_invariants` constraint). No scopes field — see [api_keys.md](api_keys.md) for detail. |
| `PasswordResetToken` | `rbac_password_reset_token` | `rbac/models/password_reset_token.py` | Single-use reset grant, TTL `PASSWORD_RESET_TOKEN_TTL` (default 900 s). Stores only `token_hash` (SHA-256 of a `secrets.token_urlsafe(32)` value) — the raw token exists once, in the emailed link, so a read of this table is not replayable. The row's existence *is* the grant: consuming or superseding one deletes it, so there is no `is_used` flag and no accumulation of spent verifiers. Generation, hashing and deletion live in `PasswordResetTokenRepository`. |
| `OrgScopedModel` | abstract | `rbac/models/org_scoped.py` | Adds `org` FK (+ index) and `created_by` FK to any resource model. `org` is declared nullable in Python; NOT NULL is enforced per-table at the DB layer after backfill. |

**Why `User` stays in `tables`.** `AUTH_USER_MODEL` is re-resolved on every
migration-graph build. Pointing it at `rbac.User` would retroactively change the
dependencies of every one of the 17 already-applied migrations that reference the user
model, aborting `migrate` on any existing database. `rbac` code that needs the user model
or its constants imports them from `tables.models.user` —
one of the two deliberate exceptions the `rbac`-must-not-import-`tables` CI check allows
(the other is `tables.swagger_schemas.common_schemas`, a shared constants module).

### 2.1 Enums (`rbac/models/enums.py`)

```python
class ResourceType(models.TextChoices):
    (
        ORGANIZATIONS,
        ROLES,
        MEMBERSHIPS,
        API_KEYS,
        FLOWS,
        AGENTS,
        TOOLS,
    )
    (
        KNOWLEDGE_SOURCES,
        FILES,
        PROJECTS,
        LLM_CONFIGS,
        SECRETS,
        AUDIT,
        USER_AUDIT,
        VOICE,
        SURFACES,
    )
    (
        WEBHOOKS,
        KEY_VALUE_TABLES,
        VENVS,
        CHATS,
        CUSTOM_LIBRARIES,
        DASHBOARD,
    )


class Permission(IntFlag):
    CREATE = 1
    READ = 2
    UPDATE = 4
    DELETE = 8
    EXPORT = 16  # 32 retired (was DOWNLOAD, folded into EXPORT)
    USE = 64  # catalog permission of `secrets`, `flows` and `chats`; see the table below
    LIST = 128  # reserved — not in the catalog, checked nowhere
```

`USE` means something different on each resource that lists it in `applicable_actions`
(`rbac/access/catalog.py`), and it is granted on no other:

| Resource | What `use` allows | Enforced by |
|---|---|---|
| `secrets` | Attach a secret to a resource or change where it is sent (§5.6) | `SecretUseService` |
| `flows` | Start and stop runs; write trigger nodes (§5.3) | `get_runnable_graph`, `get_accessible_session`, `trigger_node_access` |
| `chats` | Operator support work: claim, release, reply, test conversation | the chat service, through the effective-permissions endpoint |

On `files` and `knowledge_sources`, `EXPORT` gates download and the bulk ZIP (storage
`download-zip`; several `document_ids` on knowledge `download`). Single-file preview, and the
knowledge `content` text, return the same data inline and need only `READ`, by design: a role
that can read a file can view it.

### 2.2 Built-in roles (declared in `rbac/access/builtin_roles.json`)

The four built-in roles — name, description and every permission they hold — are declared in
**`rbac/access/builtin_roles.json`**. The file is the state, not a patch:
`python manage.py seed_builtin_roles` (run by `entrypoint.sh` on every container start, right
after `migrate`) makes the database match it exactly.

```json
"Member": {
  "description": "Builds and edits organization resources; no organization administration.",
  "permissions": {
    "flows": ["create", "read", "update", "use"],
    "knowledge_sources": ["read"]
  }
}
```

- **Absence is revocation.** A permission missing from a resource's list is removed from the role;
  a resource missing from `permissions` is removed entirely. To take a permission away, delete
  it from the file.
- **Only grantable permissions are accepted.** Each permission must be in that resource's
  `applicable_actions` in `rbac/access/catalog.py`, so `use` on `agents`, `list` anywhere, or a
  platform permission is refused. To grant a new kind of permission, add it to the catalog and enforce
  it first. This keeps every stored bit one the code enforces and the matrix can show — the
  escalation ceiling compares these masks, so a dead bit can still refuse a legitimate
  assignment.
- **An invalid file stops startup.** The whole file is validated before anything is written
  (unknown role, resource or permission; empty list; a built-in role missing from the file;
  grants on Superadmin), every error is reported at once, and the writes run in one
  transaction.
- **Roles are never deleted.** A missing built-in role is created and a changed description is
  updated; a built-in role in the database that the file does not name is only warned about —
  memberships cascade from it.
- **Superadmin** has `"permissions": {}` — its authority is `User.is_superadmin`.

`key_value_tables` has no `use` permission; its built-in grants are in `builtin_roles.json` like
every other resource. A Key-Value node's mode decides which `key_value_tables` bits configuring
it needs (`MODE_PERMISSIONS` in `tables/services/key_value_table_service.py`: read → R, write →
C and U, delete → R and D, since a delete node's session message shows the deleted values).

**To change a built-in role:** edit the JSON, run
`make django-tests ARGS="tests/command_tests/test_seed_builtin_roles.py tests/services_tests/test_builtin_role_permissions.py"`,
restart the `django_app` container. Running Django outside Docker? `make django-migrate` does not
apply the file — run `make django-manage CMD="seed_builtin_roles"` after it. **Never write a data migration for built-in roles** — the
seeder would overwrite it on the next start. Migrations `0171` … `0246`, which seeded them
before, are history: they still run on a fresh database and the command reconciles right
after. Tests get the same state: `tests/conftest.py` runs the same seeder after `flush`.

Permissions are resolved from the database on every request and never cached in the JWT, so a
change applies on the first request after the container restarts.

---

## 3. Authentication layer

Global defaults (`django_app/settings/rest_framework.py`):

```python
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rbac.identity.authentication.JwtAuthentication",
        "rbac.identity.authentication.ApiKeyAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}
```

**Every endpoint is authenticated by default.** You only ever *add* permission classes;
opening an endpoint requires an explicit `permission_classes = [AllowAny]` (currently only
first-setup, login, refresh, password-reset request/confirm, swagger-token, which is
mounted only with `DEBUG` on, and a few plugin platform views under `plugins/`).

Two authentication classes (`rbac/identity/authentication.py`), both global defaults:
- `JwtAuthentication` — `Authorization: Bearer <jwt>` → simplejwt (HS256, access 15 min,
  refresh 7 d with remember-me or 30 min without, rotation + blacklist on; the refresh
  token travels only in an HttpOnly cookie, `rbac/identity/refresh_cookie.py`). Custom claims: `email`, `is_superadmin`,
  `hash_password` (`CHECK_REVOKE_TOKEN=True`: binds the token to the password hash).
- `ApiKeyAuthentication` — `X-Api-Key: <key>` or `Authorization: ApiKey <key>` → delegates to
  `ApiKeyAuthenticator`, which resolves the raw key to an `ApiKey` row (401 when it is
  missing, revoked or expired, its owner is inactive, or — for a user key — its org is
  inactive or a non-superadmin owner has no membership there; the org check sits here
  because superadmin permission paths never re-check the org), then hands it to
  `PrincipalResolver` (`rbac/identity/api_keys/principals.py`): a `system`-type key
  resolves to `SystemServicePrincipal` (superadmin-equivalent, no `email`/`pk`); a
  `user`-type key resolves to its owner. `request.user` is that principal, `request.auth`
  is the `ApiKey` row. A user key belongs to one org (`ApiKey.org`) and acts **only in that
  org**, with the owner's live RBAC permissions there. The `X-Organization-Id` header (and an
  `org_id` URL kwarg) is ignored for it — never read, never an error. Code that needs the org
  of a user key calls `rbac.access.principals.user_api_key_org_id(request)` (the key's org,
  or `None` for any other credential) instead of reading the header; `OrgContextService`,
  `GET /api/profile/`, the flow-assistant org resolver and the admin views do so. Key
  management endpoints (`/api/profile/api-keys/`,
  `/api/admin/api-keys/`) are JWT-only (`DenyApiKeyAuth`) — see
  [api_keys.md](api_keys.md). Every write on the governance surface
  (`/api/admin/roles|memberships|organizations|users/`, including permanent
  deletion and `PATCH /api/admin/organizations/settings/`) is JWT-only, and the
  SYSTEM key is rejected there even on reads (`RestrictApiKeyToUserKeyReads`,
  prepended first by the `get_permissions` of `CrossOrgAdminViewSet`, which
  `UserAdminViewSet` extends, and of `OrganizationSelfServiceViewSet`): a leaked credential must not
  be able to rewrite governance or erase accounts or tenants. `reset-user` and the
  admin password reset are JWT-only via `DenyApiKeyAuth`. Those two, and permanent
  deletion of users and organizations, are superadmin-only by construction — they
  add no `ResourceType` and no `Permission` bit, so no custom role can ever be
  granted them.

Connections that cannot carry headers (SSE, WebSocket) use single-use Redis tickets
(`TicketService`, `rbac/identity/tickets.py`): `POST /api/auth/sse-ticket/`
or `/api/auth/ws-ticket/` with JWT or a USER API key → 30 s single-use ticket consumed
atomically via `GETDEL`, passed as `?ticket=` on the stream URL. Redis stores only
`sha256(ticket)` as the key, so Redis read access yields no replayable ticket. `consume()`
returns a `TicketHolder(user, api_key_org_id)`: a ticket issued with a USER key carries the
key's org, and every stream must refuse a row of any other org as `not_found`.

An open stream repeats its opening access check every `ACCESS_RECHECK_INTERVAL_SECONDS`
(60 s, `tables/services/session_access.py`) against the user's current row, so a user who is
deactivated, removed from the org or loses the permission stops receiving within about a
minute. Only access is re-checked, never whether the run may start. An SSE stream
(`SSEMixin`) calls the view's `recheck_access()` before its next frame, pings included, and
on a refusal ends without another frame. Its default runs `authorize()` again; a view whose
`authorize()` also admits the run overrides it. The Flow Assistant stream does: its re-check
repeats only the conversation lookup (ownership and FLOWS READ in the conversation's org), and
reply admission (spend limit, active organization, plugin suspension) is checked only when the
reply starts, so a reply in progress is never cut for a user who still has access. The
co-editing WebSocket re-checks on a timer and closes with the code `connect()` would use
(`4401`, `4404`, `4403`), and with `1011` when the re-check itself fails (for example, the
database is unreachable). Because the re-check repeats the opening check, a flow or session
moved to the recycle bin closes its open streams the same way. The chat inbox stream is not a
Django stream and does not re-check: it is bounded by `CHAT_STREAM_MAX_LIFETIME` instead (`docs/chat/configuration.md`).

Throttling (`rbac/throttles.py`) — every
anonymous credential-adjacent endpoint is covered. Exceeding any bucket returns `429` with
`Retry-After`; where a view lists several throttles, a request must pass all of them.

| Throttle | Endpoint(s) | Bucket | Default rate |
|---|---|---|---|
| `LoginThrottle` | login, swagger-token | `ip\|email` | 5/min |
| `LoginThrottle` | profile password-change request | `ip` (the view names no account field) | 5/min |
| `LoginIpThrottle` | login, swagger-token | `ip` | 20/min |
| `LoginAccountThrottle` | login, swagger-token | `email` | 30/hour |
| `PasswordResetRequestThrottle` | password-reset request | `ip\|email` | 5/hour |
| `PasswordResetRequestIpThrottle` | password-reset request | `ip` | 20/hour |
| `PasswordResetConfirmThrottle` | password-reset confirm | `ip` | 10/hour |
| `TokenRefreshThrottle` | token refresh | `ip` | 30/min |

The `ip|email` buckets limit what one address can do to one account without one user's attempts
using up the allowance of everyone behind the same NAT. They never stop an address that names a
new email on each request, since every email is a fresh bucket; that is what `LoginIpThrottle` and
`PasswordResetRequestIpThrottle` cap. `LoginThrottle` reads the email only from the body field
that the view names in `throttle_account_field`: `email` on login, `username` on swagger-token.
The password-change request names no such field, so its key is the caller's IP alone, in the same
`login` scope as logins that send no email. An `email` field that a caller adds there is ignored.

`PasswordResetConfirmThrottle` and `TokenRefreshThrottle` key on IP alone because their requests
carry no identifier to compose with — the refresh token arrives in an HttpOnly cookie, and on
confirm the only caller-supplied value is the token being guessed, so keying on it would give an
attacker a fresh bucket per attempt. All four IP-only throttles subclass DRF's `AnonRateThrottle`,
which supplies the IP key and skips authenticated callers; their views set no authentication
classes, so every caller is anonymous and the throttle always applies.

HTTP first-setup (`POST /api/auth/first-setup/`) is itself gated by
`settings.FIRST_SETUP_MODE` (default `cli_only`): it returns `403
first_setup_disabled` unless the mode is `open`. The other creation path,
always available regardless of the mode, is `manage.py create_superadmin`.
See [auth_endpoints.md](auth_endpoints.md) and
[first_setup_operations.md](first_setup_operations.md).

---

## 4. Org context layer

`OrgContextService.resolve(request, view_kwargs)` (`rbac/access/org_context.py`) is the single
implementation. Resolution order:

0. USER API key → the key's org (`user_api_key_org_id`). Steps 1 and 2 are skipped: a
   request naming another org still acts in the key's org.
1. URL kwarg `org_id` (target-context). The header is **ignored** when it is present. No
   endpoint uses it today: `/api/admin/organizations/{id}/...` routes take `pk` and check
   access in the service.
2. `X-Organization-Id` header (active-context; everything else).

Then membership is asserted (`assert_membership`, public — key creation reuses it): a
non-superadmin must have an `OrganizationUser` row in that org **and the org must be
active**. For a USER key this checks the key's owner; authentication already rejects
(`401`) a key whose owner left its org or whose org is inactive, so the `403` is reached only
if that changes during the request. Errors:

| Condition | Exception | HTTP |
|---|---|---|
| Header/kwarg missing or non-integer | `OrgContextRequiredError` (`org_context_required`) | 400 |
| Not a member (non-superadmin) | `OrgMembershipRequiredError` (`org_membership_required`) | 403 |
| Org deactivated (member or superadmin) | `OrgDeactivatedError` (`organization_deactivated`) | 403 |
| Org does not exist (superadmin) | `OrganizationNotFoundError` (`organization_not_found`) | 404 |

Superadmin skips the membership check (may target any existing, active org).
`OrgDeactivatedError` subclasses `OrgMembershipRequiredError`, so code that catches the
parent to answer 404 or "no permissions" treats an inactive org the same way. The choice
between the two for a non-superadmin is `membership_refusal` in `rbac/access/org_context.py`,
shared with `PermissionResolver`: a membership row without an active org means the org is
inactive; no row at all means not a member. A pinned principal whose pinned org is inactive
also gets `OrgDeactivatedError`.
The resolved id is cached per-request as `request._rbac_active_org_id` — both
`OrgScopedResolverMixin.get_active_org_id()` and the serializer fields share that cache,
so resolution runs at most once per request.

The **only** endpoint with soft-fail semantics is `GET /api/profile/`: a missing/invalid
header yields `active_organization_id: null` + `active_permissions: null` instead of an
error, so zero-membership users can still boot the FE.

---

## 5. Verb gate layer (permission checks)

### 5.1 ViewSets — `HasOrgPermission`

`rbac/access/gates.py`. Declare on the view:

```python
class AgentDefinitionViewSet(OrgScopedViewSetMixin, CopyActionMixin, viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, HasOrgPermission]  # order is contractual
    rbac_resource_type = ResourceType.AGENTS  # REQUIRED
    rbac_action_map = {  # optional per-view map
        **DEFAULT_ACTION_MAP,
        "copy": Permission.CREATE,
        "export_jobs": Permission.EXPORT,
    }
```

Behavior:
- Missing `rbac_resource_type` → `ImproperlyConfigured` at request time (fail loud).
- Superadmin returns `True` before any DB work.
- The required bit is looked up from `rbac_action_map` first, `DEFAULT_ACTION_MAP` second
  (`list/retrieve→READ, create→CREATE, update/partial_update→UPDATE, destroy→DELETE`).
- Viewsets over a flow's content (node, edge and note viewsets) use
  `CONTENT_FOLLOWS_ROOT_ACTION_MAP` instead: every write is `UPDATE`, because adding or removing
  a node edits the flow, the same as the bulk save. A new node viewset must use it too.
- **A custom `@action` that is not in either map is denied for every non-superadmin.**
  This is deliberate default-deny: every custom action must be mapped explicitly.
- Resolution: `OrgContextService` → `PermissionResolver.resolve(user, org_id)` →
  `EffectivePermissions.can(resource_type, bit)` → 403 with a specific message on failure.

`PermissionResolver` costs ~2 SQL per gated request (membership + role permissions).
A Redis cache seam is documented in the resolver for later.

### 5.2 Plain APIViews — `assert_org_permission`

No DRF `action` exists, so use the functional gate
(`rbac/access/asserts.py`):

```python
org_id = OrgContextService().resolve(request=request)  # or the resolver mixin
assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.CREATE)
```

The quickstart endpoint (`tables/views/views.py`) is the reference example.

### 5.3 Session / SSE surfaces — `get_accessible_session`

Sessions have no org column; they are children of their graph. Non-ViewSet session
surfaces (SSE stream, get-updates, stop) authorize via
`get_accessible_session(user, session_id, action, *, api_key_org_id)`
(`tables/services/session_access.py`): 404 when the session has no graph, then
the permission on the session's own flow: a flow the caller cannot View answers 404 like a
missing session, a viewable one without the permission 403 `entity_permission_denied`. Reading a session (SSE,
get-updates) needs `READ`; stopping one needs `USE`, as starting one does
(`get_runnable_graph`).

`api_key_org_id` is a **required** keyword on `get_accessible_session`,
`get_runnable_graph`, `assert_graph_readable`, `get_streamable_conversation` and
`assert_row_org_permission`, so no caller can forget it: a row of another org than the
key's is refused as missing, even for a member there or a superadmin. An HTTP view passes
`user_api_key_org_id(request)`; SSE and the websocket pass the ticket's `api_key_org_id`
(they resolve the user from the single-use ticket first). Pass `None` explicitly only for
a credential that is not a USER key.

The graph co-editing WebSocket (`ws/graphs/<id>/edit/`, `tables/graph_collab/consumers.py`)
follows the same pattern: the ticket carries the user (and a USER key's org, which
`TicketAuthMiddleware` puts in `scope["api_key_org_id"]`), so `connect()` calls
`assert_graph_readable(user, graph_id, api_key_org_id=...)` from the same module, which takes the org from the
graph row and needs View on that flow — what opens the graph over HTTP. A missing graph, a
binned one, another org's graph and a flow the caller cannot View all close with `4404`; `4403`
is kept for any other refusal. The check runs before the socket joins the graph's group or
presence, so a refused caller never sees the editors and is never announced to them. It is
repeated every 60 s while the socket is open (§3).

`USE` on `flows` also gates writing a trigger node (webhook, Telegram, schedule), because one starts
runs by itself. Which node types are triggers is declared once, by `starts_runs=True` on
their `NodeTypeConfig` in `tables/services/graph_bulk_save_service/registry.py`
(`TRIGGER_NODE_LIST_KEYS`, `TRIGGER_NODE_MODELS`); `tables/services/trigger_nodes.py`
derives everything else from them:

- Writing one trigger node — the bulk save and `TriggerNodeUsePermissionMixin`
  (`tables/views/mixins.py`) — calls `trigger_node_access.assert_may_write(user, flow)`:
  Run on that flow, after its View and Edit checks. It raises
  `TriggerNodesRequireUsePermissionError` (403 `trigger_nodes_require_use_permission`), an
  `EntityPermissionDeniedError` naming the flow in `denied_entities`.
  `trigger_node_access` is the shared `TriggerNodeAccess` instance.
  Updating a `WebhookTrigger` goes through `assert_may_edit_shared_webhook` in
  `WebhookTriggerViewSet.update`: Run on every flow holding a live trigger node on it
  (`TriggerNodeInspector.graphs_attached_to_webhook_trigger`), all or nothing, since
  re-keying, re-pathing or switching it Online can bring those nodes live; flows the caller
  cannot view are never named nor counted: they set `has_hidden_denied_entities`.
  `GET /api/webhook-triggers/{id}/flows/` (`flows_using_trigger`, webhooks READ) names
  up to 50 of those flows in advance, with a null `id` for a flow the caller cannot view,
  and always returns the count of all of them.
  Changing a secret's value (`PUT /api/secrets/{id}/value/`) goes through
  `assert_run_on_every_flow` over `TriggerNodeInspector.graphs_using_secret`.
- Recreating trigger nodes raises `FlowWithTriggerNodesRequiresUsePermissionError`
  (403 `flow_with_trigger_nodes_requires_use_permission`). Into a flow that exists —
  version restore, an import replacing the flow (`GraphStrategy._assert_may_replace`),
  a partial import, a recycle-bin restore of the flow — Run on that flow decides
  (`TriggerNodeAccess._assert_may_recreate_into`). A new flow — copy, import,
  create-graph — has no permissions of its own yet, so Run in the future flow permissions decides:
  `trigger_node_access.assert_user_may_recreate` (views, `GraphStrategy` for a flow the
  import creates) or `assert_may_recreate` (the import service up front, when it
  replaces nothing, with the `effective_permissions` the caller passes in). One "holds a
  trigger node" decision per source shape, on `TriggerNodeInspector`:
  `has_any_in_graph` (stored flow, copy), `has_any_in_export` (full import file),
  `has_any_in_node_entries` (the nodes a partial import creates) and
  `has_any_in_flow_entry` (version snapshot, one flow of an import file). The views
  check after the org-scoped fetch, so another org's id stays a 404; the import
  services check before their transaction opens, and `GraphStrategy` per flow inside
  it, so a refusal rolls the whole import back.
- `run-python-code` needs USE for code a trigger node owns, named by target
  (`CodeRunTarget.owner_is_trigger_node`) or by `python_code_id`
  (`trigger_node_owns_python_code`).

A new trigger node type only needs the flag.
See `roles_and_permissions.md` → "Running flows: `use` on `flows`" for the endpoint list.

### 5.4 Superadmin-only and global surfaces

- `IsSuperadmin` — org create / deactivate / reactivate / delete, cross-org user admin, grant/revoke superadmin, reset-user,
  admin password reset.
- `SuperadminWriteMixin` (`rbac/scoping/mixins.py`) — global registry/catalog ViewSets
  (the provider catalog): safe actions need `IsAuthenticated`, so API keys may read; write
  actions (plus any action named in `superadmin_write_actions`) need `DenyApiKeyAuth` +
  `IsSuperadmin` — a superadmin's session only, never the system key or a superadmin's own
  key, because a global write reaches every organization. Not org-scoped.

`CrossOrgResourceService` (`rbac/governance/cross_org_base.py`) is the base every cross-org
admin surface (roles, memberships, organizations, API keys) extends for its precise per-org
authorization. It splits the decision in two: **visibility decides the 404, the permission bit
decides the 403.**

`resolve_for_write(actor, org_id, action)` resolves the caller's permissions in one target org
and raises the resource's own 404 unless the row is visible to them. A row is visible when the
caller is a member of its org **and** holds either READ on the resource there **or** the
`action` being attempted. So there are two 404 conditions — not a member, or a member who can
neither read the resource nor hold that permission on it — and only a visible row can go on to
produce a 403 from `assert_can`. Returning 403 for an invisible row would confirm an id the
read surface reports as missing. READ-**or**-action, rather than READ alone, is what keeps the
deliberate write-without-read grant working: a role carrying `delete` but not `read` must be
able to delete, not be told the row does not exist. `action` is a required argument precisely
so every call site states which verb it authorizes.

`delegated_scope_q`, an optional class attribute a subclass may declare, is an extra queryset
restriction `apply_org_scope` applies only when a delegated (non-superadmin) caller is being
org-scoped at all — never to a superadmin, who already bypasses the org filter entirely.
`ApiKeyManagementService` sets it to exclude superadmin-owned keys from a delegated admin's
list, since the superadmin's own request already reaches them without it.

`CrossOrgAdminViewSet` (`rbac/views/cross_org_base.py`) narrows the admin read surface for a
USER API key: `requested_org_ids(request)` returns `[key org]` in place of whatever orgs the read
named (or `None`), `key_org_ids(request)` is `[key org]` for a USER key and `None` otherwise, and
`require_key_org(request, org_id)` raises a 404 outside the key's org. Every other credential
passes through unchanged. Every cross-org list (roles, memberships incl. `assignable-users`,
organizations, users, plugin role permissions) takes its org ids through them; get-by-id reads
(a role, an organization, its retention) return 404 outside the key's org. A new cross-org read
action must use them too, or a USER key reads every org its owner can.
`tests/api_tests/test_admin_surface_api_key_coverage.py` fails on any `api/admin/` route it
does not classify.

### 5.5 Service-layer guards (defense in depth)

Structural invariants are enforced inside services regardless of who the caller is, in
transactions with `SELECT FOR UPDATE`:

- `UserManagementGuards.assert_role_is_assignable` /
  `assert_user_is_assignable_member` / `assert_membership_holder_is_assignable`
  (`rbac/governance/guards.py`). `role_is_assignable` is the same rule as a
  predicate, for the assignable-roles filter.
- **the escalation ceiling** — `assert_within_ceiling`
  (`rbac/access/asserts.py`) over
  `EffectivePermissions.covers`: you cannot grant authority you do not hold.
  It compares the permissions for future items wherever a role lands on a member
  (`MembershipManagementService.add_member` / `change_role`, deleting a role that has holders);
  `assert_role_assignment_allowed` follows it with the check of every single item. Saving or
  duplicating a role is held by `EntityPermissionCeiling`
  (`rbac/access/entity_permissions/ceiling.py`), per item. `assert_within_ceiling` never inspects `is_built_in`, so built-in Org Admin
  and an over-ceiling custom role are refused identically, and it compares only
  the catalog's grantable permission bits per resource (`grantable_bits_for`) so a stored bit
  that is not a permission of its resource cannot block a legitimate grant. Superadmin bypasses
  inside `covers`.
- last-active-superadmin guard (`rbac/governance/users.py`)
- last-active-organization guard (`rbac/governance/organizations.py`)
- `RoleManagementService.assert_mutable` → `BuiltInRoleImmutableError` (403) for built-ins
- `PasswordRecoveryService.admin_reset` re-checks `is_superadmin` inside the service.
- bootstrap advisory lock (`acquire_bootstrap_lock`,
  `rbac/identity/bootstrap_lock.py`) — `FirstSetupService.setup()` and
  `ResetUserService.reset()` both take a PostgreSQL transaction-scoped
  advisory lock before checking whether a user exists, so concurrent callers
  cannot race past that check and create two bootstrap superadmins.

Follow the same pattern: view-level gate for the verb, service-level guard for the
invariant.

---

### 5.6 Write-point checks — Use on each secret a write affects

One check is neither a verb gate nor a structural invariant: whether this write changes
**which secrets a resource uses, where it sends them, or the code that reads them**. It needs Use
on **each** of those secrets, by the caller's role and its item rules, on top of the endpoint's
own permission.

**Serializers never check permissions.** They validate shape. The rule lives in
`SecretUseService` (`tables/services/secrets/secret_use_service.py`), which knows nothing
about requests or serializers, with one `check_<entity>_write(actor, instance, data)` per
entity in `tables/services/secrets/secret_use_checks.py` (realtime entities:
`realtime/services/secret_use.py`). `instance` is the persisted row
(`None` on create); `data` is `serializer.validated_data`, and a key absent from it means
"unchanged". The write point calls the check **after** validation and **before** the write.

**The rules.** Each compares "after this write" with "persisted now", so a resend of the
stored value is free — that is what makes `graph/{id}/save`, which resubmits the whole graph
on every save, usable without `USE`.

1. **New reference** — a FK/M2M links to a secret it does not link to now (any value on
   create). Keeping or clearing a link is free. Binned secrets the row already links to count as
   linked (`tables/services/secrets/linked_ids.py`).
2. **New marker** — an LLM or embedding config's `extra_headers` or `connection`, or the
   `settings` of a surface's python tool connection, gains an
   `epicstaff_secret(<name>)` name it does not have now. Keeping or removing markers is free.
3. **Destination change on a secret-bearing row** — the row, after the write, carries a
   secret, and the place it sends requests changes:
   - `LLMConfig` / `EmbeddingConfig`: each `connection` field the catalog marks `endpoint`
     (`parameter_registry.yaml`) for the config's provider before or after the write: a base
     URL, an Azure deployment, an AWS / OCI / Vertex region, a Vertex / watsonx project or an
     OCI compartment. A key no provider declares counts too. Reported as
     `connection.<field>`. Switching to a `model` that LiteLLM routes to another provider or
     to a URL in the model's name counts too, reported as `model`; a switch within one
     vendor is free.
   - `LLMModel` / `EmbeddingModel`: a new `name` or provider that moves where the model routes,
     while any config that uses it carries a secret.
   - `DecisionConfig`: its `provider` and the endpoint fields of its `connection`.
   - `OpenAIRealtimeConfig`: `base_url`, when either API-key secret is set.
   - `McpTool`: `transport` (the URL the agent connects to, sending `auth_secret`), when
     `auth_secret` is set. A PUT that resends the stored `transport` is not a change. A PUT
     that omits `transport` never reaches the check: `McpToolViewSet.update` back-fills the
     missing field with `None`, which the serializer rejects with a 400.

   "Carries a secret" means an API-key secret reference or any marker in `extra_headers` or
   `connection`.
4. **Code change** — what runs with a declared secret changes, which needs Use on
   each of them (`check_code`): the `code`, `entrypoint`,
   `venv_id` or `global_kwargs` of a PythonCode that declares one; a Python code tool's
   `variables`; the `settings` of a surface's python tool
   connection; or the `libs` of a venv such code runs in.

An Azure `api_version` chooses between API versions, not a host, so it is not a
destination. `None`, `""` and a missing key are the
same destination (all mean "the provider's default"), so a client sending `""` where nothing
is stored is not denied.

No actor (no user to resolve), or an actor that is not a member of the org, is denied when a
change needs `USE` — fail-safe, not fail-open.

**Pinned-org principals (a plugin's service account).** On top of the rules above, a
principal implementing `PinnedOrgPrincipal` is held to the rules in
`tables/services/secrets/pinned_principal_rules.py`; people are never limited by them:

- Every secret a row references *after* the write — changed or not, carried by the payload or
  persisted — must pass `principal.may_reference_secrets` (`SecretUseService.check_references`),
  and every marker in a config's `extra_headers` or `connection` must name such a secret
  (`check_markers`, via
  `may_reference_marker_names`; a name no secret has is refused). So a nested PythonCode is
  checked on every write of it, even one that leaves `secret_ids` out. The denial is a
  `SecretUseDeniedError` whose message names no secret.
- It never sets, changes or clears an endpoint field of an LLM or embedding config's
  `connection` (the fields the catalog marks `endpoint`: a base URL, an Azure deployment, a cloud
  region or project), on create or update: `check_llm_config_write` /
  `check_embedding_config_write` refuse it before any other secret check. A decision config's
  endpoint fields and a model name that routes to a URL are refused too.
  `ModelEndpointNotSettableError` renders as a 400 keyed by
  each field (`connection.base_url`); the import strategies re-raise it as a `ValidationError`.
  The same holds for an `OpenAIRealtimeConfig`'s `base_url`, whether or not the config has a key
  (`check_openai_realtime_config_write`, reported as `base_url`). Every such check calls
  `refuse_destination_change_by_principal`. `McpTool.transport` is not covered: it is mandatory,
  and a plugin may set it.
- A run or indexing job it starts is refused with `409 secret_marker_not_referenceable` when a
  marker it would resolve names a secret it may not reference (`assert_may_resolve_markers`,
  called by the plugin run guard and `process-rag-indexing/`).
- A request authenticated with a plugin credential whose user does not implement the protocol is
  refused with 403 (`IncompletePluginCredentialError`, a Django `PermissionDenied`) by
  `actor_from_request` (`pinned_principal_of_request`), never taken for a person.

`actor_from_request` keeps one `SecretActor` per request, so the caller's role and secrets are read
at most once per request, however many nodes a bulk save checks.

**Concurrent writes.** Most rules read only the row they write, and a save writes the whole
row, so of two concurrent writes of one config the later one wins entirely; neither leaves a
mix of one write's secret and the other's destination. A check that does lock rows it reads
(the LLM and embedding config and model checks lock the model rows) sets
`secret_use_check_locks_rows = True`, which makes `SecretUseCheckedViewSetMixin` run the
check and the save in one `transaction.atomic()`. The viewsets of a flow's nodes always run
both in one, opened by `GraphContentWriteViewSetMixin` (`tables/views/graph_content_writes.py`),
which goes before `SecretUseCheckedViewSetMixin`.

**Write points.** Every place that saves a secret-bearing entity runs its check:

| Write point | How |
|---|---|
| Model viewsets (LLM / embedding configs and models, decision configs, realtime configs, Twilio channel, MCP tool, Python code tool, surface, Python / webhook-trigger / Telegram-trigger / task / agent node, webhook trigger) | `SecretUseCheckedViewSetMixin` (`tables/views/secret_use.py`) with `secret_use_check = check_<entity>_write`; place it **before** the `OrgScoped*` mixin, whose `perform_create` does not call `super()` |
| Paths that bypass `perform_create` / `perform_update` (Twilio channel upsert in `create`, `WebhookTriggerViewSet`'s own overrides) | `self.run_secret_use_check(instance, data)` |
| Graph bulk save | `NodeTypeConfig.secret_use_check` in `tables/services/graph_bulk_save_service/registry.py`; run per node after its serializer validates |
| Classification decision table node | `ClassificationDecisionTableNodeService.create_or_update` calls `check_cdt_node_write` |
| Quickstart | `QuickstartView.post` calls `check_quickstart` before `quickstart_service.quickstart` |
| Config and model import | `SecretUseCheckedStrategy` (`ai_models/import_export/strategies/secret_use_checked.py`) runs the strategy's `secret_use_check`, the same check as the API (`check_openai_realtime_config_write` for an OpenAI voice config), on every row it creates; actor from the importing user |
| Copied or imported surface connections | `check_new_connection_settings` |
| Venv libraries | the venv viewset (`proxies/sandbox/views.py`) calls `check_venv_write` |

PythonCode is always nested: each parent's check calls `check_python_code_write` with the
attribute it nests it under.

**Import by name.** An export file carries secrets by name. The import's `SecretDeclarationBinder`
(`tables/services/secrets/declaration_binder.py`, reached through `IDMapper.secret_binder`)
decides each name for the importer: it links only a secret the importer holds Use on; one the
importer can only view is reported as `not_referenceable`, a hidden one as `not_found`. It creates
a placeholder only when the importer's permissions for future secrets hold View, Create and Use.

**Error shape.** A secret the caller can view but not use → `EntityPermissionDeniedError`
(403 `entity_permission_denied`), naming every such secret of the write once
(`SecretUseService.one_write`). A secret the caller cannot view, or one that does not exist →
`SecretUseDeniedError(field_path, message)`, whose answer never tells the two apart; so does a
binned secret without Use, a caller who may act on no secret, and a plugin principal's refusal.
The write point lets either propagate (rolling back any open transaction).
`custom_exception_handler` (`utils/exception_handler.py`) renders `SecretUseDeniedError` as a `ValidationError`
of `denial.field_errors()`, nested along `field_path`: the usual 400 envelope with the field
as the item's `attr`, e.g. `("python_code", "secret_ids")` → `attr` `python_code.secret_ids`.
Graph bulk save catches it and reports it per node, with `attr`
`<list_key>.<index>.python_code.secret_ids`; the 403 refuses the whole save. The config import strategy also
catches it and raises the same `ValidationError`, like every other rejection in that strategy
(its callers and unit tests handle one kind of error). Because the check runs after
validation, a shape error (an undeclared `get_secret`) wins over a `USE` denial.

**Adding a secret-referencing field.**

1. Add or extend the entity's `check_<entity>_write` in `secret_use_checks.py` (reference,
   marker, destination and code rules as they apply).
2. Wire it at **every** write point that saves the entity — viewset `secret_use_check`, any
   custom write path (`run_secret_use_check`), the bulk-save `NodeTypeConfig`, services.
3. Map the serializer to the check in `SECRET_USE_CHECK_BY_SERIALIZER`
   (`tests/services_tests/test_secret_reference_coverage.py`). That test discovers every
   writable serializer field targeting `Secret` and fails on one whose serializer is not
   mapped and not in `EXEMPT` (which needs a written reason). It proves the mapping, not the
   wiring — add an API test for the write point too (`tests/api_tests/test_secret_use_*.py`).
4. Add the field to `GUARDED_REFERENCES` in
   `tests/plugins_tests/test_plugin_secret_references.py`, which proves every check refuses a
   plugin's reference to a secret it did not create.

**Deliberately ungated.**

- **Deleting a node that declares secrets** in the bulk save: it only drops the declaration
  (pinned by `TestUngatedPathsStayUngated`).
- **No user-chosen destination**: the Telegram bot key (always the Telegram Bot API), the
  ElevenLabs and Gemini realtime configs (fixed provider hosts), the Twilio channel token
  (verifies inbound signatures and is sent only to Twilio's own API). Only their reference rule applies.
- **Quickstart** names no destination: it uses the provider's fixed model name
  (`QuickstartService._model`) and leaves each config's `connection` empty, so it never
  attaches the key to a URL the caller chose.

Copying code that declares secrets, restoring a version and creating a flow from a version need Use
on each of them (`EntityReferenceGuard`); a recycle-bin restore asks `SecretCodeAccess`.

Kept links to binned secrets are not a permission rule: `KeptLinkPrimaryKeyRelatedField`
reads "what the row links to now" from `tables/serializers/utils/persisted_links.py`
(`current_linked_ids`, through the nested serializers' `parent_attribute` /
`get_current_secret_reference` hooks).

---

## 6. Row scope layer (queryset scoping)

All mixins live in `rbac/scoping/mixins.py` and share `OrgScopedResolverMixin`
(`get_active_org_id()`). **Place the org mixin before every other base except the ones below**, so
its `get_queryset`/`perform_create` wrap the concrete ViewSet's. These go before it:
`GraphContentWriteViewSetMixin` (always first), `SecretUseCheckedViewSetMixin` (§5.6),
`EntityPermissionQuerysetMixin` or `_FlowContentViewSetMixin` (§6A), and
`BuiltInWriteProtectedMixin`.

| Mixin | Use for | Declares | Behavior |
|---|---|---|---|
| `OrgScopedViewSetMixin` | Top-level resources owning an `org` FK (Graph, AgentDefinition, LLMConfig, SourceCollection, Label, …) | — | filters `org_id=active`, stamps `org_id` + `created_by` on create |
| `OrgScopedChildViewSetMixin` | Children scoped through a parent FK (nodes, edges, sessions, …) | `org_filter_path = "graph__org_id"` | filters through the path; on create and update asserts the parent is in the active org (404 otherwise); does NOT stamp org |
| `OrgScopedHybridViewSetMixin` | Shared built-ins + per-org custom rows (LLMModel via `is_custom`, PythonCodeTool via `built_in`, …) | `global_visibility_q`, `custom_create_values` | lists built-ins OR own-org rows; creates always stamped org + forced out of the built-in subset |
| `BuiltInWriteProtectedMixin` | Any hybrid registry whose built-ins must be immutable via the API (the provider `*Model` tables: `LLMModel`, `EmbeddingModel`) | — | 403 `built_in_model_immutable` on update/destroy of an `org IS NULL` row, **including for superadmin**; place before the org mixin |
| `OrgScopedQuerysetMixin` | Non-standard scope (multiple parents, hybrid-parent visibility) | `get_org_scope_q(org_id)`, optional `scope_distinct` | applies your Q |
| `OrgScopedServiceViewSetMixin` | Views delegating to services with raw ids (knowledge endpoints) | — | `get_in_active_org_or_404(model, pk, org_path=...)` helper |

`CopyActionMixin.copy` stamps `org_id=get_active_org_id()` when the host viewset is
org-scoped.

### 6.1 Serializer-level reference scoping (write isolation)

Queryset scoping protects reads; **FK references in writes** are protected by dedicated
fields (`rbac/scoping/fields.py`):

- `OrgScopedPrimaryKeyRelatedField(queryset=..., org_lookup="org_id")` — strict targets
  without item rules (LLMConfig, OpenAIRealtimeConfig, Label…).
  `org_lookup` accepts paths like `"graph__org_id"`.
- `OrgVisiblePrimaryKeyRelatedField(queryset=...)` — hybrid targets without item
  rules (LLMModel, EmbeddingModel): built-ins (`is_custom=False`) OR own-org rows. Use this one for hybrid targets, otherwise built-ins
  become unreferenceable.
- `org_visible_q(model, org_id)` / `org_visible_queryset(model, org_id)` — the same rule
  for non-serializer code paths (e.g. string-encoded `tool_ids` resolution).

A reference to a flow, agent, Python or MCP tool, knowledge source, secret or file uses
`EntityPermissionRelatedField` instead (§6A); it applies the org scope too.

Both fields **require `context={"request": request}`**. Without it they deny all pks
(empty queryset) and log a warning — fail-safe, not fail-open. Services that construct
serializers manually (e.g. `graph_bulk_save_service/service.py`) must thread the request
into every serializer context.

Serializer rules for org-scoped models:

1. `read_only_fields = ["org", "created_by"]` always (the mixin stamps them; the client
   never chooses the org).
2. Every writable FK/M2M pointing at an org-scoped model must use one of the fields
   above — a plain `PrimaryKeyRelatedField` (or an implicit one from `fields="__all__"`)
   validates against the unfiltered table and is a cross-org injection hole.
3. Prefer explicit `fields = [...]` over `fields = "__all__"` so a new FK added to the
   model cannot silently ship unscoped.

---

## 6A. Per-item layer

Flows, agents, Python tools, MCP tools, knowledge sources, secrets, and files and folders can carry a
rule per role and item. For these kinds the verb gate only says "the role holds this permission on
at least one item"; the item itself must be checked too.

**Two masks.** `RolePermission.permissions` holds the future permissions (what a new item gets).
`allowed_permissions` is computed: the future permissions plus everything the role's item rules give.
`EffectivePermissions.can()` reads the computed mask (the gate); `can_by_default()` and `covers()`
read the future permissions. Ask `can_by_default()` for anything about an item that does not exist yet.

**Answers.** A hidden item → 404 (as a reference: 400 "object does not exist"), exactly like a missing
one. A viewable item without the permission → 403 `entity_permission_denied`, naming it. Never count
a hidden item; the refusal only says that some are affected.

| You write | Use |
|---|---|
| A viewset of the items | `EntityPermissionQuerysetMixin` **before** the org mixin, `entity_permission_kind = "flow"`, `HasOrgPermission`. `get_object()` then checks the item. |
| A viewset of rows that belong to an item | The same, plus `entity_permission_root_path = "graph"` (its first step is the parent field of `org_filter_path`) and `rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP`: every write needs Edit on the item. |
| A viewset of a flow's nodes, edges or notes | `GraphContentWriteViewSetMixin` first, then `_FlowContentViewSetMixin` (it sets the kind and the path, and keeps a row in its flow), then `OrgScopedChildViewSetMixin`. Copy `FileExtractorNodeViewSet` in `tables/views/model_view_sets.py`. |
| An action that takes ids | `self.assert_entity_action(ids, Permission.X)` |
| An `APIView` or service view | `self.get_in_active_org_or_404(Model, pk, entity_action=Permission.X)` (it asks the verb gate too), or `EntityPermissionResolver.for_request(request).assert_can(kind_for("flow"), ids, Permission.X, not_found=NotFound())`. `assert_org_permission` alone is not enough. |
| A change that reaches items the caller did not name (every flow using a trigger) | `resolver.assert_can_on_every(kind, items, Permission.X)` |
| A list, count or report outside a viewset | `resolver.accessible(kind)` |
| A serializer field that references an item | `EntityPermissionRelatedField(kind="agent")`: View on a new reference (a secret: Use too; a subflow: Run too); an unchanged one is free. A secret that may be binned while still linked uses `KeptLinkPrimaryKeyRelatedField`, and `SecretUseService` decides Use (§5.6). |
| References set without a serializer (import, copy, version restore) | `EntityReferenceGuard(resolver).assert_may_reference(...)`; in an import, `IDMapper` maps only onto items the importer may view and checks the references when its `_writing()` block ends. |
| The item's serializer | `EntityActionsAllowedSerializerMixin`: `entity_actions_allowed` for the UI. |
| A save that checks file access, or Use on secrets in code | First `lock_org_checked_saves(org_id)` inside the transaction, before any row lock (409 `org_save_in_progress` after 10 s). |

The mixin is in `rbac/scoping/entity_permission_mixins.py`, the field in
`rbac/scoping/entity_permission_fields.py`, the rest in `rbac/access/entity_permissions/`.

Three tests hold new code to this: a new route must be classified in
`tests/api_tests/test_entity_permission_hidden_sweep.py`, a new reference field must pass
`tests/api_tests/test_entity_permission_serializer_guard.py`, and a check on the resource type alone
for one of these kinds must be listed with a reason in
`tests/services_tests/test_entity_permission_lint.py`.

**Adding a kind of item.**

1. An entry in `_KINDS` (`rbac/access/entity_permissions/registry.py`): its permissions, the
   permission a reference needs, its rule model.
2. The rule model in `rbac/models/entity_permission.py`, with the item link in
   `soft_delete_kept_link_fields` (a binned item keeps its rules), and its migration.
3. For a new resource type, its words in `_FUTURE_ROW_WORDS` (`_wording.py`).
4. The viewsets, serializers and reference fields above; if it is exported, its entry in
   `_ENTITY_PERMISSION_KINDS` (`import_export/permissions.py`).
5. Frontend: `EntityKind` (`roles.model.ts`), `FLAT_ENTITY_KINDS_OF_RESOURCE` and
   `ITEM_NOUNS_OF_RESOURCE` (`role-access.util.ts`), `ENTITY_KIND_LABELS`
   (`denied-entities-message.util.ts`).
6. Tests: `test_entity_permission_kinds.py` and the hidden-item sweep.

The decisions behind this are in [adr/README.md](adr/README.md); start with
[0001](adr/0001-item-rule-replaces-future-permissions.md) and
[0002](adr/0002-new-items-follow-the-future-permissions.md).

---

## 7. Wire contracts

### 7.1 Headers

| Header | Meaning |
|---|---|
| `Authorization: Bearer <jwt>` | End-user auth |
| `X-Api-Key` / `Authorization: ApiKey <key>` | Service auth: a user key acts in its own org with its owner's permissions there; the system key acts as a superadmin service principal |
| `X-Organization-Id: <int>` | Active org for active-context endpoints (JWT and the system key). Ignored with a user API key. CORS-allowlisted in settings. |

### 7.2 Permissions for the FE

- `GET /api/permissions/catalog/` — static taxonomy from
  `rbac/access/catalog.py` (`RESOURCE_TYPE_METADATA`,
  `ACTION_METADATA`). This file is the **single source of truth** for which permissions apply
  to which resource type; the FE matrix, role serializers, and bitmask↔codes conversion
  all read it.
- `GET /api/permissions/me/` (header required) — `{org_id, is_superadmin, role,
  permissions}` where `permissions` is `"*"` for superadmin or
  `{resource_type: [action_code, ...]}` with **every** catalog resource present (zero
  permissions surface as `[]`).
- Wire format is always permission-code strings, never raw bitmask ints
  (`rbac/access/bitmask.py` converts both ways, filtering non-applicable bits).

### 7.3 Error envelope

`utils/exception_handler.custom_exception_handler` renders domain exceptions from
`rbac/exceptions.py` as
`{"type", "errors": [{"code", "detail", "attr", "context"}]}`: `type` is
`client_error` below 500 and `server_error` from 500 up, `errors` is never empty, and `attr`
names the field at fault as a dotted path (null for an error of the request as a whole).
A field error is a dict `detail` (`FormValidationError({"name": ["..."]})`), and extra facts
safe to show any client go in the exception's `context`. Reuse existing codes
(`org_context_required`, `org_membership_required`, `organization_deactivated`, `permission_denied`,
`built_in_role_immutable`, `built_in_model_immutable`,
`last_active_organization`, `last_superadmin`, …) and add new exceptions
to that module — never raw `Response({"error": ...})`.

---

## 8. Recipes — covering new code with RBAC

### 8.1 New top-level org-owned resource

If the resource is, or belongs to, a kind with item rules, follow §6A as well.

1. **Model** — inherit the mixin first: `class Widget(OrgScopedModel, models.Model)`.
   If the model had a globally-unique `name`, drop `unique=True` and add a per-org
   `UniqueConstraint(fields=["org", "name"])`.
2. **Migrations** — three steps, per the established convention (run `makemigrations`
   for schema steps; hand-write only the RunPython/RunSQL bodies):
   - schema: nullable `org` + `created_by`;
   - backfill, only when the table already has rows: in a `RunPython`, take the default org with
     `apps.get_model("rbac", "Organization").objects.filter(is_default=True).first()` (depend on
     the latest `rbac` migration), then call `assign_default_org(apps, "tables.Widget", org)` from
     `tables/migrations/_helpers.py`. If there is no default org, there is nothing to backfill:
     return early. Don't use `resolve_default_org`: it looks the model up in `tables`, which the
     model left in migration 0250;
   - `RunSQL` `ALTER TABLE ... ALTER COLUMN org_id SET NOT NULL`.
3. **ViewSet**:

   ```python
   class WidgetViewSet(OrgScopedViewSetMixin, viewsets.ModelViewSet):
       permission_classes = [IsAuthenticated, HasOrgPermission]
       rbac_resource_type = ResourceType.<CLOSEST_TYPE>
       queryset = Widget.objects.all()          # NEVER pre-filter the manager
       serializer_class = WidgetSerializer
   ```

   Map any custom `@action` in `rbac_action_map` or it is default-denied.
4. **Serializer** — explicit `fields`, `read_only_fields = ["org", "created_by"]`,
   org-scoped fields for FK references (§6.1).
5. **Resource type** — reuse the closest existing `ResourceType`. Only add a new one when
   the resource genuinely needs its own permission column; that requires: enum value +
   `RESOURCE_TYPE_METADATA` entry + the resource's grants for each built-in role in
   `rbac/access/builtin_roles.json` (no migration, §2.2) + FE catalog pickup (automatic via
   the catalog endpoint).
6. **Tests** (pattern: `tests/api_tests/test_org_scoping_core.py`):
   - create lands in the active org with `created_by` stamped;
   - list returns only active-org rows;
   - cross-org detail → 404; cross-org FK reference in a write → 400 "Invalid pk";
   - viewer/member role matrix → 403 on denied verbs;
   - missing header → 400 `org_context_required`.

### 8.2 New child resource (no own org column)

If the resource is, or belongs to, a kind with item rules, follow §6A as well.

No model change. ViewSet: `OrgScopedChildViewSetMixin` + `org_filter_path`
(`"graph__org_id"`, `"agent_node__graph__org_id"`, `"session__graph__org_id"`, …) + `HasOrgPermission` with the
parent's resource type. The mixin already blocks creating a child under another org's
parent. In the serializer, the parent FK should still use `OrgScopedPrimaryKeyRelatedField`
so updates cannot re-point the child cross-org.

### 8.3 New hybrid resource (shared built-ins + org customs)

Model: `OrgScopedModel` + a discriminator flag (`built_in` or `is_custom`), `org` stays
nullable (built-ins keep `org=NULL` — do not flip NOT NULL). Name uniqueness must be
**per-org plus a partial constraint for the built-in subset** — Postgres treats NULLs as
distinct, so a `UniqueConstraint(org, name, ...)` alone leaves built-ins uncovered, while a
global one lets one org's private name block another's (pitfall #9).
ViewSet: `OrgScopedHybridViewSetMixin` with `global_visibility_q` and
`custom_create_values` (forcing new rows out of the built-in subset), with
`BuiltInWriteProtectedMixin` before it — the hybrid queryset deliberately includes built-ins so they
are *readable*, and the same queryset backs `get_object`, so without the second mixin every
org can edit and delete them.
Serializer: the discriminator flag and any `predefined`-style provenance flag must be
`read_only` — `custom_create_values` only guards create, so a writable flag lets a `PATCH`
promote an org's row into the shared bucket.
References to it from other serializers: `OrgVisiblePrimaryKeyRelatedField`.

**Resolution by name, not pk** (seeding commands, quickstart, importers) must filter on
`org` explicitly, and must state a *precedence* when both a built-in and an own-org row can
match: `org_visible_queryset(...)` returns both, and `.first()` on it has no `ORDER BY`, so
the result is whatever Postgres feels like returning. See
`CatalogModelResolver` (used by `QuickstartService._model`) for the pattern (the built-in
wins over the org's own row), and
`upload_models.py` for the built-ins-only form (`org__isnull=True`) — Django strips
`__`-lookups from `get_or_create`/`update_or_create` create params, so that filter narrows
the lookup without leaking into the created row.

### 8.4 Plain APIView / service-delegating endpoint

For an item with rules, fetch it with `entity_action` (§6A):

```python
class MyView(OrgScopedServiceViewSetMixin, APIView):
    def post(self, request, pk):
        org_id = self.get_active_org_id()
        # Asks the verb gate, then Edit on this flow; a hidden flow is a 404.
        flow = self.get_in_active_org_or_404(Graph, pk, entity_action=Permission.UPDATE)
        # A resource without item rules: assert_org_permission(request.user, org_id,
        # ResourceType.X, Permission.Y), then get_in_active_org_or_404(Model, pk).
        service.do_thing(org_id=org_id, ...)             # pass org_id explicitly
```

Services must take `org_id` as an explicit parameter — never resolve the org inside a
service, and never trust ids in the payload without an org-scoped fetch.

### 8.5 Streaming (SSE/WS) endpoint

1. Client obtains a ticket (`/api/auth/sse-ticket/` or `/ws-ticket/`).
2. Your consumer/view consumes it (`sse_ticket_service.consume(ticket)`) → a
   `TicketHolder` or 401 `invalid_sse_ticket`. `SSEMixin` sets `self.user` and
   `self.api_key_org_id` for you.
3. Authorize against the org that owns the streamed object (for sessions:
   `get_accessible_session`; for a graph: `assert_graph_readable`), passing
   `api_key_org_id` so a USER key's ticket cannot stream another org's row. Never trust an
   org id supplied in the query string. Authorize before joining any channel group.

### 8.6 Global (non-org) resource

Registry/catalog rows: `SuperadminWriteMixin` (ViewSet; writes are session-only). A global
plain APIView pairs `[IsAuthenticated, DenyApiKeyAuth, IsSuperadmin]` on its write methods.
Do not org-scope. If ordinary org members must be able
to write it, it is not global — scope it instead.

### 8.7 Import/export & background paths

Any code creating resources outside a normal ViewSet (importers, quickstart, copy
services) must receive the resolved `org_id` from the view layer and stamp it on every
created row (see `tables/import_export/strategies/graph.py::create_entity` and
`GraphCopyService`). Never look up the default org as a fallback for a request-driven
path — the default org is only for bootstrap and data migrations.

References such code sets to items with rules go through `EntityReferenceGuard`, and a write that
checks file access or secrets takes `lock_org_checked_saves` first (§6A).

---

## 9. Common pitfalls (each one has been a real bug)

1. **`fields = "__all__"` on a serializer whose model gained an org-scoped FK** — the FK
   materializes as an unscoped `PrimaryKeyRelatedField` → cross-org injection.
2. **Constructing serializers without `context={"request": ...}`** in services — org
   fields deny everything (fail-safe) and the write breaks; thread the request through.
3. **Custom `@action` not added to `rbac_action_map`** — 403 for every non-superadmin;
   symptoms look like a permissions bug, cause is the deliberate default-deny.
4. **Wrong mixin order** — an org mixin after the concrete ViewSet never runs its
   `get_queryset`, so rows leak; an item mixin (§6A) after the org mixin is just as wrong.
   The order is in §6.
5. **Filtering in the model manager instead of the view** — breaks migrations, admin
   tooling, and superadmin behavior. Keep org filtering in the view layer.
6. **Returning 403 for a cross-org row on a detail route** — leaks existence; queryset
   scoping already produces the correct 404. Only the verb gate returns 403.
7. **Checking membership but not the permission bits** (or vice versa) on hand-rolled
   APIViews — use `assert_org_permission`, which does both via the resolver.
8. **Forgetting `custom_create_values` on a hybrid viewset** — a created row defaults
   into the built-in subset and becomes visible to every org.
9. **New unique constraint left global** instead of per-org — org A blocks org B from
   using a name it cannot even see.
10. **Trusting payload-supplied user/org identifiers** — the authenticated context
    (`request.user`, resolved org id) is the only source of truth.

---

## 10. Service & file index

| Concern | File (`src/django_app/...`) |
|---|---|
| Auth backend (JWT + API key) | `rbac/identity/authentication.py` |
| Login/logout/first-setup/reset-user/introspect views | `rbac/views/auth.py` |
| First-time setup | `rbac/identity/first_setup.py`, `rbac/identity/superadmin_bootstrap.py` |
| First-setup mode gate | `rbac/identity/first_setup_mode.py` |
| Bootstrap advisory lock (first-setup + reset-user) | `rbac/identity/bootstrap_lock.py` |
| CLI superadmin creation | `rbac/management/commands/create_superadmin.py` |
| Password recovery (request/confirm/admin/CLI) | `rbac/identity/passwords/recovery.py` + `rbac/identity/passwords/*` |
| Profile + avatar + 2-step password change | `rbac/profile/service.py`, `rbac/views/profile.py` |
| Profile-change broadcast (presence card refresh) | `rbac/signals.py` (`profile_updated`, sent by `rbac/views/profile.py`), received by `tables/signals/profile_signals.py`, which calls `tables/graph_collab/notifications.py` (`GraphEditNotifier.notify_profile_updated`) |
| Cross-org management base | `rbac/governance/cross_org_base.py` (`CrossOrgResourceService`), `rbac/views/cross_org_base.py` (`CrossOrgAdminViewSet` + `superadmin_actions` mixed gate) — reused by roles / memberships / orgs / API keys |
| Org management (list/read/rename permission-aware; create/deactivate superadmin) | `rbac/governance/organizations.py`, `rbac/views/organizations.py` |
| Membership management (cross-org, MEMBERSHIPS-gated, assignment ceiling) + assignable-user lookup | `rbac/governance/memberships.py`, `rbac/views/memberships.py` |
| User account admin (superadmin: create / grant-revoke SA / activate-deactivate) | `rbac/governance/users.py`, `rbac/governance/guards.py`, `rbac/views/users.py` |
| Roles CRUD + authoring ceiling + immutability guard + `?assignable_org_ids=` filter + the org-scoped `assigned_count` | `rbac/governance/roles.py`, `rbac/views/roles.py` |
| Escalation ceiling on future permissions (assignment; the per-item one is in `entity_permissions/ceiling.py`) | `rbac/access/asserts.py` (`assert_within_ceiling`), `rbac/access/effective.py` (`covers`, `bits_of`) |
| Item rules: kinds, resolver, role editor, per-item ceiling, reference guard | `rbac/access/entity_permissions/`, `rbac/scoping/entity_permission_mixins.py`, `rbac/scoping/entity_permission_fields.py`, `rbac/serializers/entity_permission_fields.py` |
| API key management (cross-org, API_KEYS-gated: list/revoke/delete members' keys, scoped by the key's own org) | `rbac/governance/api_keys.py`, `rbac/views/api_keys_admin.py` |
| Self-service API keys (one org per key, cap 5 per user and org) + key-org lookup | `rbac/identity/api_keys/service.py`, `rbac/views/api_keys.py`, `rbac/access/principals.py` (`user_api_key_org_id`) |
| Admin read limit for a USER API key | `rbac/views/cross_org_base.py` (`CrossOrgAdminViewSet.requested_org_ids`, `key_org_ids`, `require_key_org`) |
| Permission gate (ViewSet) | `rbac/access/gates.py` (`HasOrgPermission`, `IsSuperadmin`, `DenyApiKeyAuth`) |
| Permission gate (APIView) | `rbac/access/asserts.py` |
| Session/SSE and graph co-editing WS authorization | `tables/services/session_access.py`, `tables/views/sse_views.py`, `tables/graph_collab/consumers.py` (stays in `tables` — sessions are children of the graph, not an RBAC concept) |
| Org resolution | `rbac/access/org_context.py` |
| Effective permissions + resolver | `rbac/access/effective.py`, `rbac/access/resolver.py` |
| Action maps & catalog | `rbac/access/action_map.py`, `rbac/access/catalog.py` |
| Built-in roles (state + seeder + command) | `rbac/access/builtin_roles.json`, `rbac/access/builtin_roles.py`, `rbac/management/commands/seed_builtin_roles.py` |
| Bitmask helpers | `rbac/access/bitmask.py` |
| SSE/WS tickets | `rbac/identity/tickets.py` |
| Queryset mixins | `rbac/scoping/mixins.py` |
| Serializer org fields | `rbac/scoping/fields.py` |
| Domain exceptions | `rbac/exceptions.py` |
| Throttles | `rbac/throttles.py` |
| Backfill helper for migrations | `tables/migrations/_helpers.py` (`assign_default_org`, stays in `tables` — a migration-time helper, not an RBAC runtime concern) |
| Storage org enforcement | `tables/views/storage_views.py`, `tables/services/storage_service/manager.py` |

Reference test suites: `tests/api_tests/test_rbac_auth.py`,
`test_rbac_user_management.py`, `test_rbac_permission_enforcement.py`,
`test_rbac_organization_management.py`, `test_rbac_user_profile.py`,
`test_org_scoping_core.py`, `tests/services_tests/test_permission_resolver.py`,
`tests/graph_collab/test_presence_state_updated.py` (profile-change broadcast;
this suite requires `daphne`).
