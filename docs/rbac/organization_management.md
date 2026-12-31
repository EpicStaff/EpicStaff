# Organization Management

Managing `Organization` rows from the admin panel. The surface is **adaptive**:
list / read / rename are permission-driven per org; creating and
(de)activating an organization are platform-level and stay superadmin-only.

Anonymous → 401. Authenticated without the required permission → 403
(`code: permission_denied`). Base URL in examples: `http://localhost:8000`.

---

## Quick reference

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/admin/organizations/` | `ORGANIZATIONS.READ` in ≥1 org (superadmin → all) | List organizations |
| GET | `/api/admin/organizations/{id}/` | `ORGANIZATIONS.READ` in that org, or superadmin | Read one org's settings |
| PATCH | `/api/admin/organizations/{id}/` | `ORGANIZATIONS.UPDATE` in that org, or superadmin | Rename / settings |
| PATCH | `/api/admin/organizations/settings/` | `ORGANIZATIONS.UPDATE` in the active org (`X-Organization-Id`), JWT only | Change `audit_retention_days` of the active org |
| GET, PATCH | `/api/admin/organizations/{id}/retention/` | `ORGANIZATIONS.READ` / `UPDATE` in that org, or superadmin | Data retention settings |
| GET, PATCH | `/api/admin/organizations/{id}/model-policy/` | `ORGANIZATIONS.READ` / `UPDATE` in that org, or superadmin | Which models the org may use |
| GET | `/api/admin/organizations/{id}/model-policy/models/` | `ORGANIZATIONS.READ` in that org, or superadmin | Models the policy can list |
| POST | `/api/admin/organizations/` | **superadmin** | Create an organization |
| POST | `/api/admin/organizations/{id}/deactivate/` | **superadmin** | Soft-deactivate |
| POST | `/api/admin/organizations/{id}/reactivate/` | **superadmin** | Re-activate |
| DELETE | `/api/admin/organizations/{id}/` | **superadmin**, JWT only | Permanently delete an organization |

`ORGANIZATIONS.READ` gates only this **admin/settings surface**. Seeing which
orgs you belong to (the org switcher, `/api/profile/` `memberships[]`) comes
from membership and needs no permission. The built-in **Org Admin** role holds
`ORGANIZATIONS` READ + UPDATE for its own org; Members and Viewers hold neither.

---

## Response shape

```json
{
  "id": 7, "name": "Acme Inc", "is_active": true,
  "member_count": 12,
  "config": {
    "audit_retention_days": 30,
    "sessions_effective_days": 90, "conversations_effective_days": 90, "audit_effective_days": 180,
    "retention_timezone": null
  },
  "created_at": "…", "updated_at": "…",
  "admins": [{"id": 4, "email": "boss@acme.com", "display_name": "Acme Boss", "avatar_url": null}]
}
```

In `config`, `audit_retention_days` is how far back members may see audit events (`0` =
unlimited; superadmins and Org Admins always see everything). It deletes nothing. The
`*_effective_days` values are how long the data is actually stored, in days (`0` = forever);
they are set through `/retention/`.

`admins[]` (list endpoint only) is the users holding the built-in **Org Admin**
role in that org, ordered by `joined_at, user_id`. When an org has zero Org Admins,
**superadmin** viewers see a fallback of the oldest active superadmin (so the
column is never empty for them); delegated admins never see that fallback. The
single-org endpoints (retrieve / create / rename / deactivate / reactivate) omit
`admins`.

---

## GET `/api/admin/organizations/`

**Permission-aware & paginated** (`count/next/previous/results`, page size 50,
max 200). A superadmin sees every org; anyone else sees only the orgs where they
hold `ORGANIZATIONS.READ`.

**Query params:** `is_active` (`true`/`false`; unset → all), `search`
(case-insensitive on name), `org_ids` (comma-separated; a forbidden id →
**403 fail-loud**), `ordering` (`name` | `created_at` | `member_count`, prefix
`-` for descending; default active-first then name), `page` / `page_size`.

`member_count` counts `OrganizationUser` rows across all roles.

## GET `/api/admin/organizations/{id}/`

Read one org's settings. Requires `ORGANIZATIONS.READ` in that org (or
superadmin). An org you can't access → **404 `organization_not_found`** (no
existence leak) — both an org you don't belong to and one where you hold no
`ORGANIZATIONS.READ`.

## PATCH `/api/admin/organizations/{id}/`

Rename / edit settings. Requires `ORGANIZATIONS.UPDATE` in that org (or
superadmin). Body: `name` and `audit_retention_days` (0–36500, `0` = unlimited), at
least one of them, e.g. `{"name": "Acme International"}`. No-op if nothing changes.
An org you cannot see → **404** (no existence leak): one you're not a member of,
or one where you hold neither `ORGANIZATIONS.READ` nor `ORGANIZATIONS.UPDATE`. A
member who can see the org (holds `ORGANIZATIONS.READ`) but lacks
`ORGANIZATIONS.UPDATE` → **403**, so a 403 never confirms an org the list won't
show you.

- `400 organization_name_conflict` — case-insensitive duplicate.
- `400 invalid` — empty / whitespace-only / wrong type, a value out of range, or neither field sent.

## POST `/api/admin/organizations/` (superadmin)

Body `{"name": "Acme Inc"}` (trimmed; ≤255; non-blank), optionally with
`audit_retention_days` (default `0`). **201** → the org
(`member_count: 0`). `400 organization_name_conflict` on a case-insensitive
duplicate.

## POST `/api/admin/organizations/{id}/deactivate|reactivate/` (superadmin)

Soft (de)activation; memberships are preserved. Idempotent. Deactivate refuses
to leave the system with zero active organizations → **400
`last_active_organization`**. Unknown id → **404**.

Deactivating an org removes it from delegated admins' scope — only a superadmin
can manage or reactivate an inactive org.

Deactivating an org also stops it from starting new runs until it is reactivated: manual
flow runs and test runs, webhook, Telegram and schedule triggers, voice channels, realtime
conversations and code test-runs. A superadmin's runs are refused too, with **409
`organization_inactive`**; a refused trigger is logged at most once a day per trigger node. Sessions
already running are not stopped.

Any other request naming a deactivated org (in `X-Organization-Id`, the `org_id` URL kwarg
or an `org_id` in the body) by one of its members or a superadmin gets **403 `organization_deactivated`**
("This organization has been deactivated."). A caller who is not a member still gets
**403 `org_membership_required`**, so a non-member learns neither that the org exists nor
that it is deactivated. Run admission (above) and plugin grants to a deactivated org answer
with the different code **409 `organization_inactive`**: there the request itself is refused,
not the caller's access to the org.

## DELETE `/api/admin/organizations/{id}/` (superadmin)

Permanently removes an organization **and everything it owns**. Irreversible,
and far larger in blast radius than `deactivate` — every flow, session,
agent, tool, LLM and embedding config, secret, knowledge collection,
storage entry, custom role and membership in that organization is destroyed,
along with its files in object storage. Nothing is transferable to another
organization.

Superadmin only, and **JWT only**: API keys are refused (403).

**Query params:** `dry_run` (`true`/`1` → preview and delete nothing;
absent or `false` → perform the delete; a value that is not a boolean, is blank
or is repeated → **400 `invalid`**, nothing is deleted).

**Request body (real delete only):**

```json
{"verification_phrase": "delete-Acme Inc"}
```

The phrase is `delete-` followed by the organization's `name`, matched exactly:
case-sensitive, no trimming. It is checked on the current value when the
delete runs, so a rename between preview and delete makes it fail. The body is
ignored when `dry_run=true`, so a preview needs none. Swagger does not render
request bodies on DELETE; send the body from an API client (e.g. Postman) as
raw JSON.

Returns **200** in both modes:

```json
{
  "organization_id": 7,
  "affected_resources": {
    "sessions": 340,
    "flow": 12,
    "storage_files": 219
  }
}
```

`affected_resources` maps a short resource name to how many of that
resource the delete removed (or would remove, under a preview). Only
nonzero resources appear. The organization row itself is not listed — it
is identified by `organization_id`. Most of the report is built from
Django's own deletion collector, which counts exactly what the real call
removes for every model it can reach by walking foreign keys from the
organization. Some data sits outside that walk and is swept
separately, before the cascade runs: knowledge collection content
(`SourceCollection`, its documents, and any `DocumentContent` left
unreferenced elsewhere — the collector can see the first two but never the
content, since that FK points the other way) and the non-org-scoped
`RealtimeAgentChat` rows linked to the
organization through their voice configs (rather than left behind with their FKs nulled, which is what
the collector alone would do). Their counts are folded into
`affected_resources` identically whether `dry_run` is `true` or `false`, so
for the resources these sweeps cover, a preview and the real delete always
agree. `storage_files` is a single
combined count: the MinIO objects under the organization's storage prefix,
plus the `ConversationRecording` audio files orphaned by the swept
`RealtimeAgentChat` rows. Two more counts come from outside the database rows:
`plugin_data` (plugins that will be asked to delete the organization's data) and
`chat_conversations` (chat service conversations, only with `CHAT_ENABLED`).

The organization's stored files and voice recordings are deleted inside the delete's
transaction: if that fails, the delete is refused with **503
`organization_storage_not_purged`** and can be repeated. Its venvs, custom libraries, chat
conversations and export/import archives are removed after the delete commits; a failure
there is only logged.

Running sessions in the organization are asked to stop via the same
best-effort, fire-and-forget mechanism used elsewhere in the platform (Redis
pub/sub, no delivery confirmation); a session owned by a crew replica other
than the one currently listening for it may keep running until that
replica's own reconciliation catches up. This delete does not wait for or
verify that sessions actually stopped, and there is no need to deactivate
the organization first.

- `400 default_organization_not_deletable` — the org carries the
  `is_default` flag. No endpoint changes that flag.
- `400 last_organization` — would leave the platform with no active organizations.
- `400 invalid_verification_phrase` — real delete only: `verification_phrase`
  is missing or does not match the organization's current name. Nothing is deleted.
- `400 invalid` — a bad `dry_run`; on the real delete also when the body is not a JSON object, or
  `verification_phrase` is not a string.
- `404 organization_not_found` — unknown id.

Default models are one row per organization, so the organization's own row is deleted
with it and other organizations' defaults are not affected.

Blockers apply in **both** modes, so `dry_run=true` is a safe pre-flight
check. The verification phrase is the exception: it is checked only on the
real delete, after the `404` and the blockers above.

Built-in roles are global (`org=NULL`) and survive; only the organization's
own custom roles are removed.

---

## Notes for the FE

| Behavior | Note |
|---|---|
| Organizations tab visibility | Show it where the caller holds `ORGANIZATIONS.READ` (or is superadmin). Plain members don't see it, but still see their orgs in the switcher. |
| Rename button | Enable per row where the caller holds `ORGANIZATIONS.UPDATE`. |
| Create / deactivate | Superadmin-only — hide for everyone else. |
| Delete button | Superadmin-only — hide for everyone else. Always call with `?dry_run=true` first and show the user the row counts before the real call. Keep the real delete disabled until the user types `delete-<organization name>` exactly, and send it as `verification_phrase`. |
| Delete vs deactivate | Deactivate is reversible and preserves everything. Delete is permanent and destroys all org content. Do not present them as neighbouring actions. |
| Default org | Identified by an internal `is_default` flag, not by name; renaming is safe. |
| 401 vs 403 | 401 = no/expired credential. 403 = valid credential, insufficient permission. |
