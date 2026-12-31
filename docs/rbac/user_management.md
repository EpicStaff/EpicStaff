# User & Membership Management

Two surfaces manage people, and the split matters:

- **Memberships** — `/api/admin/memberships/` — permission-driven and cross-org.
  Who belongs to an organization and what role they hold, in every org where you
  hold the `MEMBERSHIPS` permission. Any custom role carrying that permission
  opens this surface, not only the built-in Org Admin role.
- **User accounts** — `/api/admin/users/` — **superadmin only**. The global
  account entity: create accounts, grant/revoke superadmin, deactivate/reactivate.

Adding someone to your organization is a *membership* operation on an account that
already exists. Creating the account itself is a superadmin operation. The two are
never combined.

Anonymous → 401. Authenticated without the required permission → 403
(`code: permission_denied`). Base URL in examples: `http://localhost:8000`.

---

## Memberships — `/api/admin/memberships/`

Org is **data** — in the body on create, taken from the membership row on every
other write. These endpoints do not use the `X-Organization-Id` header, and the
list spans organizations.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/admin/memberships/` | `MEMBERSHIPS.READ` in ≥1 org | Cross-org member list |
| GET | `/api/admin/memberships/assignable-users/` | `MEMBERSHIPS.CREATE` in ≥1 org | Accounts you may add |
| POST | `/api/admin/memberships/` | `MEMBERSHIPS.CREATE` in the target org | Add an existing user to an org |
| PATCH | `/api/admin/memberships/{id}/` | `MEMBERSHIPS.UPDATE` in the row's org | Change a member's role |
| DELETE | `/api/admin/memberships/{id}/` | `MEMBERSHIPS.DELETE` in the row's org | Remove a member |

The door gate is coarse — it passes if you hold the permission in at least one org.
The precise per-org check runs behind it, and it answers two questions in order:
**can you see this membership**, and **do you hold the permission the request needs**. A
membership you cannot see is **404**, indistinguishable from one that doesn't
exist — that covers both an org you don't belong to and an org where you hold
neither `MEMBERSHIPS.READ` nor the permission the request needs. Only once the row is
visible does a missing permission surface as **403**, so a 403 never confirms a
membership id the list won't show you.

### Membership row shape

```json
{
  "id": 55,
  "org": {"id": 10, "name": "Acme"},
  "user": {"id": 42, "email": "bob@acme.com", "display_name": "Bob", "avatar_url": null, "is_active": true, "last_login": null},
  "role": {"id": 3, "name": "Member"},
  "joined_at": "2026-08-13T10:00:00Z"
}
```

### GET `/api/admin/memberships/`

Paginated (`count/next/previous/results`, page size 50, max 200). One row per
`(user, org, role)` — a user in three of your orgs is three rows.

**Query params:** `org_ids` (comma-separated; a forbidden id → **403 fail-loud**
for the whole request; omitted → every org you can read members in; superadmin →
all), `search` (case-insensitive on email or display_name), `role_id` (exact
role; a built-in role id spans orgs), `status` (`active` | `inactive` on the
member's account), `ordering` (`email` | `joined_at` | `role` | `org`, prefix
`-` for descending; default `org, email`). Invalid `role_id`/`status` → **400
`invalid`**.

### GET `/api/admin/memberships/assignable-users/`

The accounts you may add to an organization — the list behind the person picker.

You see active, non-superadmin accounts that already belong to at least one
organization where you can read members. In other words: the people you can
already see, and nobody else. A superadmin sees every active non-superadmin
account, including those that belong to no organization yet.

Paginated (page size 50, max 200). **Query params:** `search`
(case-insensitive on email or display name), `page`, `page_size`.

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 42,
      "email": "bob@acme.com",
      "display_name": "Bob",
      "avatar_url": null,
      "org_ids": [10]
    }
  ]
}
```

`org_ids` is where that person already belongs, limited to the organizations you
can read — use it to mark those organizations as already-joined instead of
attempting an add that would be rejected.

If someone you need is not in the list, they belong to no organization you can
see. Add them by email (below), or ask a superadmin.

### POST `/api/admin/memberships/`

Links an **existing** account to an organization.

```json
{"org_id": 10, "user_id": 42, "role_id": 3}
```

Provide `org_id`, `role_id`, and **exactly one** of `user_id` or `email`. Pick
`user_id` from the assignable-users list; either field also reaches an account
outside that list.

- Unknown email/user_id → **404 `user_not_found`**.
- Already a member → **400 `membership_already_exists`**.
- Target is a superadmin → **400 `superadmin_not_assignable`**.
- Target account is deactivated → **400 `user_not_active`**.
- Unknown role_id → **404 `role_not_found`**.
- Non-assignable role (the global Superadmin role, or a custom role from another
  org) → **400 `invalid_role_assignment`**.
- Role grants permissions you do not hold in that org → **403
  `permission_escalation_denied`** (the escalation ceiling — see `PATCH` below).
- Target org you can't access → **404** (no existence leak).

**201** → the membership row.

**By design:** anyone with `MEMBERSHIPS.CREATE` in an organization can add
**any** active, non-superadmin user on the deployment to it, by email or by
`user_id`, not only people they can already see, and without that user's
consent. After the add, that user is a member, so the caller sees their email and
display name like any other member. The distinct errors above also tell such a
caller whether an email or id is an account, and whether it is a superadmin or
deactivated. Grant `MEMBERSHIPS.CREATE` only to people you trust with this.

### PATCH `/api/admin/memberships/{id}/`

`{"role_id": 2}`. Subject to the **escalation ceiling**: you may only assign a
role whose permissions are all within your own in that organization, so holding
`MEMBERSHIPS.UPDATE` does not let you hand out authority you lack — promoting
someone to Org Admin requires holding Org Admin's permissions yourself.
Exceeding it → **403 `permission_escalation_denied`**. The rule is identical for
built-in and custom roles, and superadmin bypasses it. See
[roles_and_permissions.md](roles_and_permissions.md) for the full rule and for
`?assignable_org_ids=`, which lists exactly the roles you may assign.

A non-superadmin **cannot change their own membership** → **403
`cannot_modify_self_membership`**. A membership held by a superadmin cannot be
re-roled → **400 `superadmin_not_assignable`**. **200** → the row.

### DELETE `/api/admin/memberships/{id}/`

Removes the membership; the account stays. The member's personal API keys in
this organization are deleted in the same transaction (keys in their other
organizations stay — see [api_keys.md](api_keys.md#lifecycle)). A non-superadmin **cannot remove their
own membership** → **403 `cannot_modify_self_membership`**. There is no
last-org-admin guard — a superadmin is the recovery path if an org loses its last
delegated admin. **204**.

---

## Superadmins are not organization members

A superadmin already reaches every organization and holds every permission there,
so a membership row would grant them nothing. The rule follows from that:

- A superadmin **cannot be added** to an organization → `400 superadmin_not_assignable`.
- A superadmin's membership **cannot be re-roled** → same error. You cannot make a
  superadmin a Viewer in your org; they are a superadmin everywhere.
- **Granting superadmin removes that person's organization roles.** If Bob is Org
  Admin of Acme and Member of Beta, granting him superadmin drops both rows — he
  no longer needs them.
- **Revoking superadmin does not bring them back.** Bob lands with no
  organizations and must be added again by an admin. Warn before granting.
- Removing a superadmin's membership is still allowed, and is how a leftover row
  is cleaned up.

Superadmins remain fully visible in user listings; they are simply never listed as
members of an organization.

---

## User accounts — `/api/admin/users/` (superadmin only)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/admin/users/` | List accounts (paginated, filterable) with their memberships |
| POST | `/api/admin/users/` | Create an account; optionally assign an initial org + role |
| POST | `/api/admin/users/{id}/grant-superadmin/` | Set `is_superadmin=true` |
| POST | `/api/admin/users/{id}/revoke-superadmin/` | Set `is_superadmin=false` (last-active-superadmin guard) |
| POST | `/api/admin/users/{id}/deactivate/` | Set `is_active=false` (last-active-superadmin guard) |
| POST | `/api/admin/users/{id}/reactivate/` | Set `is_active=true` |
| DELETE | `/api/admin/users/{id}/` | Permanently delete an account — **JWT only** |

### GET `/api/admin/users/`

Paginated (`count/next/previous/results`, page size 50, max 200). Returns
`UserResponse` (id, email, display_name, avatar, avatar_url, is_superadmin, is_active,
last_login, created_at, updated_at, `memberships[]`).

**Query params:**

| Param | Behavior |
|---|---|
| `org_ids` | Comma-separated org ids, e.g. `10,20`. Keeps accounts holding a membership in at least one of them. A non-integer value → **400 `org_context_required`**. |
| `search` | Case-insensitive match on email **or** display name. |
| `status` | `active` \| `inactive`, on the account's `is_active`. Any other value → **400 `invalid`**. |
| `role_id` | Exact role id, held in at least one org in scope. A built-in role id spans orgs. Non-integer → **400 `invalid`**. |
| `is_superadmin` | `true` \| `false` \| `1` \| `0`. Any other value → **400 `invalid`**. |
| `ordering` | `email` \| `created_at` \| `display_name`, prefix `-` for descending. An unrecognized value falls back to the default, newest account first then email. |
| `email` | Email-substring match. Superseded by `search` when both are sent. |
| `organization_id` | A single org id. Superseded by `org_ids` when both are sent. |
| `page`, `page_size` | Standard pagination. |

Filters compose; each narrows the previous.

`org_ids` and `role_id` are resolved through the accounts' membership rows, so
an account with no membership in the requested organizations is excluded. That
includes **superadmins**, who hold no membership rows at all — `?is_superadmin=true`
without `org_ids` lists them. It also includes accounts created without an
`organization_id`, which belong nowhere until an admin adds them.

`?org_ids=,` — separators carrying no ids — scopes the request to no
organization and returns an empty page. `?org_ids=` with an empty value, and
omitting the param altogether, both apply no org filter.

Each row's `memberships[]` always lists every organization the account belongs
to. `org_ids` selects which accounts appear, never which of their memberships
are shown.

### POST `/api/admin/users/`

```json
{"email": "new@example.com", "password": "StrongPass123!", "display_name": "New User", "organization_id": 1, "role_id": 3}
```

`email` must pass the new-account email rule (see `auth_endpoints.md` → first
setup): only letters, digits and `. _ - +` before the `@`, starting and ending
with a letter or digit, at most 64 characters before the `@` and 254 in total,
and an ASCII domain whose last label is 2+ letters. `POST /api/admin/memberships/` with
`email` only looks up an existing account, so it keeps the RFC check.

`display_name` is optional: it's trimmed and must be a non-blank string of at
most 255 characters; omit it or send `null` to derive it from the email
(`anna-maria@x.com` → `"Anna Maria"`).

`organization_id` and `role_id` are optional; with `organization_id` and no
`role_id` the server assigns the built-in **Member** role. **201** →
`UserResponse`. Errors: `400 email_already_exists`, `400 invalid_role_assignment`,
`400 invalid`, `404 organization_not_found`, `404 role_not_found`.

Setting `organization_id` matters more than it looks: an account created without
one belongs to no organization, so it appears in no delegated admin's
assignable-users list. Placing a new account in its first organization is part of
creating it.

### grant/revoke-superadmin, deactivate/reactivate

Idempotent, empty body, return `UserResponse`. `revoke-superadmin` and
`deactivate` refuse to remove the **last active superadmin** →
**400 `last_superadmin`**. Unknown id → **404 `user_not_found`**; non-numeric id
→ **404** from the URL resolver.

`grant-superadmin` also clears the target's memberships — see "Superadmins are not
organization members" above. Their personal API keys stay. `revoke-superadmin` deletes
the target's personal API keys in every organization they are not a member of, in the
same transaction (see [api_keys.md](api_keys.md#lifecycle)).

### DELETE `/api/admin/users/{id}/`

Permanently removes an account. **Irreversible** — this is not the soft
`deactivate`. Superadmin only, and **JWT only**: API keys are refused (403),
so a leaked credential cannot erase accounts.

**Query params:** `dry_run` (`true`/`1` → preview and delete nothing;
absent or `false` → perform the delete; a value that is not a boolean, is blank
or is repeated → **400 `invalid`**, nothing is deleted).

**Request body (real delete only):**

```json
{"verification_phrase": "delete-jane@acme.com"}
```

The phrase is `delete-` followed by the account's `email`, matched exactly:
case-sensitive, no trimming. It is checked on the current value when the
delete runs, so an email change between preview and delete makes it fail. The body is
ignored when `dry_run=true`, so a preview needs none. Swagger does not render
request bodies on DELETE; send the body from an API client (e.g. Postman) as
raw JSON.

Returns **200** in both modes:

```json
{
  "user_id": 42,
  "affected_resources": {
    "memberships": 1,
    "api_keys": 2
  }
}
```

`affected_resources` maps a short resource name to how many of that
resource the delete removed (or would remove, under a preview). Only
nonzero resources appear. The user row itself is not listed — it is
identified by `user_id`. An avatar file, if present, appears as
`"avatar": 1`.

**Deleting an account does not delete the content that account created.**
Flows, agents, tools and secrets they authored stay in their organization
with `created_by` set to null — but since no rows are destroyed by this,
it is not reported in `affected_resources` at all. What is destroyed, and
does appear: memberships, API keys, password-reset tokens, LLM model
favorites, flow-assistant conversations, and saved audit and flow filter
presets. Guided-tour progress and per-flow view settings are destroyed too, but
not reported. Their avatar file is deleted.
Any refresh token they hold is blacklisted, so existing sessions cannot be
renewed.

The flow sessions the account started are kept, and the copy of its email is
removed from them and from the dashboard's session statistics, also when
every account is wiped by `reset_user`. Statistics rows for past days may
still show the account's numeric id, and exports downloaded earlier are not
changed.

- `400 cannot_delete_self` — a superadmin cannot delete their own account.
- `400 last_superadmin` — cannot delete the last active superadmin.
- `400 invalid_verification_phrase` — real delete only: `verification_phrase`
  is missing or does not match the account's current email. Nothing is deleted.
- `400 invalid` — real delete only: the body is not a JSON object, or
  `verification_phrase` is not a string.
- `404 user_not_found` — unknown id.

Blockers apply in **both** modes: a `dry_run=true` call against a blocked
target returns the same 400, so it doubles as a safe pre-flight check. The
verification phrase is the exception: it is checked only on the real delete,
after the `404` and the blockers above.

---

## Behavioral notes

| Behavior | Note |
|---|---|
| Adding a member | Pick from the assignable-users list, or supply an exact email. Any user on the deployment can be added by email; after that you see their email and name (by design). If the email has no account, you get a 404 — a superadmin creates the account first on `/api/admin/users/`. |
| Removing a member | Also deletes the member's personal API keys in that organization. Their keys in other organizations stay. See [api_keys.md](api_keys.md#lifecycle). |
| Who the picker shows | People already visible to you through an org where you can read members. Superadmins and deactivated accounts never appear. |
| Assigning roles | Populating the role picker needs `ROLES.read` in the org (to list options) plus `MEMBERSHIPS.update` to assign. You can only assign roles whose permissions are within your own, on future items and on every single item. `GET /api/admin/roles/?assignable_org_ids=<org>` lists the roles whose future permissions are within yours; one that gives more than you hold on a single item is still listed, and assigning it answers `permission_escalation_denied` naming the items you can view. |
| Admin-only roles cannot onboard | A role holding only `MEMBERSHIPS`/`ROLES` can assign **nothing**: every built-in grants workspace permissions it does not hold, so the ceiling refuses them and the assignable list comes back empty. Give such a role the permissions it needs to hand out (typically the `read` permission on the workspace resources), or use Org Admin. |
| Self-management | You cannot change or remove your own membership; another admin or a superadmin does it. |
| Deactivated orgs | Drop out of a delegated admin's scope; only a superadmin manages members in an inactive org. |
| 401 vs 403 | 401 = no/expired credential. 403 = valid credential but insufficient permission. |
| Submitted values | A validation error never echoes a submitted value back. |

## Error reference

| Code | Status | Meaning |
|---|---|---|
| `user_not_found` | 404 | No account for that email or id |
| `membership_already_exists` | 400 | Already a member of that organization |
| `superadmin_not_assignable` | 400 | Target is a superadmin — cannot be added or re-roled |
| `user_not_active` | 400 | Target account is deactivated |
| `invalid_role_assignment` | 400 | Global Superadmin role, or a custom role from another org |
| `permission_escalation_denied` | 403 | The role being assigned grants permissions you do not hold in that org, on future items or on a single item; `context` names up to 20 of the items |
| `cannot_modify_self_membership` | 403 | You cannot change or remove your own membership |
| `membership_not_found` | 404 | No such membership, or one you cannot see (an org you don't belong to, or one where you hold neither `MEMBERSHIPS.READ` nor the permission the request needs) |
| `organization_not_found` | 404 | No such organization, or you cannot access it |
| `email_already_exists` | 400 | An account with that email exists |
| `last_superadmin` | 400 | At least one active superadmin must remain |
| `cannot_delete_self` | 400 | You cannot permanently delete your own account |
| `invalid_verification_phrase` | 400 | Permanent delete: `verification_phrase` is missing or is not exactly `delete-<email>` |
| `permission_denied` | 403 | You can see the membership but lack the required `MEMBERSHIPS` permission (one you cannot see is a 404 instead) |
| `invalid` | 400 | Field validation, a bad list filter, a bad `dry_run`, or a malformed permanent-delete body (not a JSON object, or a non-string `verification_phrase`) |
| `org_context_required` | 400 | A non-integer value in `?org_ids=` |
