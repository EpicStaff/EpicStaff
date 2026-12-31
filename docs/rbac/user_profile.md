# User Profile — `/api/profile/`

The user-facing profile surface. Replaces the deprecated
`/api/auth/me/` and `/api/auth/password-change/` endpoints (both
removed in Story 6).

**Auth:** every endpoint below accepts a JWT or a USER API key (`ApiKeyAuthentication`),
which acts as the user who owns it; only `PATCH /api/profile/preferences/<section>/` refuses
API keys. A SYSTEM API key has no user behind it and
gets a 403.

---

## Overview

Eight endpoints. Read, partial update, avatar upload/delete, UI
preferences, guided tours, and a two-step password change.

| Method | URL | Purpose |
|---|---|---|
| GET | `/api/profile/` | Read own profile (id, email, display name, avatar URL, memberships). |
| PATCH | `/api/profile/` | Update mutable fields: `display_name`, `custom_shortcuts`. |
| POST | `/api/profile/avatar/` | Upload or replace avatar (multipart). JPEG / PNG, ≤ 10 MB (`DJANGO_AVATAR_MAX_SIZE`). |
| DELETE | `/api/profile/avatar/` | Clear avatar. |
| PATCH | `/api/profile/preferences/<section>/` | Change one section of the UI preferences (`general`, `flow_editor`, `code`, `lists`). JWT only. Returns the section. |
| POST | `/api/profile/tours/<tour_key>/complete/` | Mark a guided tour as completed or skipped. Returns the full profile. |
| POST | `/api/profile/password-change/request/` | Step 1: verify current password, get a ticket. |
| POST | `/api/profile/password-change/confirm/` | Step 2: consume ticket, set new password, get a fresh JWT pair. |

---

## FE integration flows

### 1. Loading the profile page

`GET /api/profile/` → render name, email, avatar (or default if `avatar_url` is null), and a read-only list of organizations + role.

Memberships are filtered to active organizations only and sorted by `joined_at` ascending.

For a **superadmin**, `memberships[]` lists **every active organization**, each with the built-in `Superadmin` role, so the org switcher can reach any org. Entries carry `id: null` and `joined_at: null` (there is no stored membership row), and are ordered by organization name.

With a user API key, `memberships[]` holds the key's organization alone (a superadmin's key too): the key acts only there (see [api_keys.md](api_keys.md#mcp-style-usage-api-key-in-its-organization)).

### 2. Changing display name

`PATCH /api/profile/` with `{"display_name": "Alice Doe"}`. Response is the full updated profile — re-render directly.

To clear: `{"display_name": null}`. Empty string is rejected.

JWT is NOT re-issued — the FE does not need to refresh tokens. Just refetch the profile (or read the response body).

### 3. Uploading or replacing the avatar

`POST /api/profile/avatar/` with `multipart/form-data`; form field name `avatar`. The previous file (if any) is deleted server-side after the DB write commits.

Validation errors come back as 400 with one of these `code` values:

| Code | Meaning | UI guidance |
|---|---|---|
| `invalid` | Field is missing | "Please choose a file." |
| `invalid_avatar` | File is not a valid JPEG or PNG | "Only JPEG or PNG images are allowed." |
| `avatar_too_large` | File exceeds `DJANGO_AVATAR_MAX_SIZE` | Echo the message — it includes the max in MB. |

Response on success: the full updated profile (`avatar_url` now non-null).

### 4. Removing the avatar

`DELETE /api/profile/avatar/` → 204 No Content. Subsequent `GET /api/profile/` returns `avatar_url: null`. FE renders the default avatar (initials / generic icon).

### 5. Two-step password change

This is a deliberate, sequenced UX. Do not collapse into one form submit.

**Step 1 — current password.**

1. Show a form with one field: "Current password."
2. On submit, `POST /api/profile/password-change/request/` with `{"current_password": "..."}`.
3. Response 200 → `{ "ticket": "...", "expires_in": 300 }`. **Store the ticket in component state / memory only.** Never write it to `localStorage`, `sessionStorage`, or a URL.
4. Reveal the "New password" form.

Errors:
- `400 invalid_current_password` → keep the user on step 1; show "Wrong password."
- `400 invalid` → missing field; render each item of `errors[]` next to the field its `attr` names.
- `429` → "Too many attempts, try again in N seconds" (parse `Retry-After` header).

**Step 2 — new password.**

1. Show "New password" field (and "Confirm new password" if you want FE-side parity check).
2. On submit, `POST /api/profile/password-change/confirm/` with `{"ticket": "...", "new_password": "..."}`.
3. Response 200 → `{ "access": "..." }`, and the new refresh token replaces the HttpOnly refresh cookie (send the request with `withCredentials: true`). **Replace the in-memory access token with the new one.** Every other session for this user is now invalid; this device remains logged in.

Errors and recovery:
- `400 invalid_password_change_ticket` → the ticket is unknown, expired (default 5 min), already used, or doesn't belong to this user. UI: "Session timed out, please re-enter your current password." Drop the user back to step 1.
- `400 invalid` with `attr: "new_password"` → weak new password (including one too similar to the account's email). The ticket is not consumed: keep on step 2 and retry with it. Render the `detail` of each item in `errors[]`.

A submitted value is never sent back in an error response.

### 6. Migrating from `/api/auth/me/` and `/api/auth/password-change/`

`GET /api/profile/` returns **a strict superset** of the old `/me/` payload, plus `avatar_url` and `is_active`. Drop-in replacement.

| Old `/me/` field | New `/profile/` field | Notes |
|---|---|---|
| `id` | `id` | unchanged |
| `email` | `email` | unchanged |
| `display_name` | `display_name` | unchanged |
| `avatar_url` | `avatar_url` | unchanged |
| `is_superadmin` | `is_superadmin` | unchanged |
| — | `is_active` | new |
| — | `created_at`, `updated_at` | new |
| `memberships[].organization.{id,name}` | `memberships[].organization.{id,name,is_active}` | `is_active` added; only `is_active=true` orgs ever appear |
| `memberships[].role.{id,name}` | `memberships[].role.{id,name}` | unchanged |
| `memberships[].joined_at` | `memberships[].joined_at` | unchanged |
| — | `memberships[].id` | new — the `OrganizationUser` row id |

For a superadmin the same `memberships[]` block lists every active organization with the `Superadmin` role (`id` and `joined_at` are `null`).

`POST /api/auth/password-change/` is gone. Replace with the two-step flow described in §5 above.

---

## Reference

### GET `/api/profile/`

**Response 200:**

```json
{
  "id": 4,
  "email": "user1@example.com",
  "display_name": "Alice",
  "avatar_url": "http://host/media/avatars/4/9f2b1e0a8c.png?<signature>",
  "is_superadmin": false,
  "is_active": true,
  "last_login": "2026-05-11T14:20:00.000000Z",
  "created_at": "2026-05-06T10:04:42.284563Z",
  "updated_at": "2026-05-11T14:22:00.000000Z",
  "memberships": [
    {
      "id": 4,
      "organization": {"id": 5, "name": "Five id:5", "is_active": true},
      "role": {"id": 2, "name": "Org Admin"},
      "joined_at": "2026-05-06T10:04:42.288373Z"
    }
  ],
  "active_organization_id": null,
  "active_permissions": null,
  "completed_tours": ["quick-start"],
  "custom_shortcuts": {"custom": [], "overrides": {}},
  "preferences": {"general": {}, "flow_editor": {}, "code": {}, "lists": {}}
}
```

The sections of `preferences` are shown empty here; the response has every setting of each section, defaults included. The payload also has `avatar`, the same URL as `avatar_url`.

For a superadmin, `memberships[]` lists every active organization with the `Superadmin` role; each such entry has `id: null` and `joined_at: null`.

### PATCH `/api/profile/`

**Request:** any subset of editable fields.

```json
{ "display_name": "Alice Doe" }
```

To clear: `{"display_name": null}`. Empty object `{}` is a 200 no-op (returns current profile).

**Response 200:** the full updated profile (same shape as GET, but `active_organization_id` and `active_permissions` are always `null`).

### POST `/api/profile/avatar/`

`multipart/form-data` with one field: `avatar` (image file).

**Response 200:** the full updated profile (`avatar_url` now non-null).

### DELETE `/api/profile/avatar/`

No body.

**Response 204** No Content.

### POST `/api/profile/password-change/request/`

```json
{ "current_password": "..." }
```

**Response 200:**

```json
{ "ticket": "k7Xq8...", "expires_in": 300 }
```

Throttled by `LoginThrottle` (default 5/min, env `DJANGO_LOGIN_THROTTLE_RATE`). The view names no
account field, so the bucket is the caller's IP alone, shared with the login scope rather than per account.

### POST `/api/profile/password-change/confirm/`

```json
{ "ticket": "k7Xq8...", "new_password": "..." }
```

**Response 200:**

```json
{ "access": "..." }
```

The new refresh token is not in the body: it is set as the refresh cookie, keeping the remember-me choice of the cookie the request carried (see [auth_endpoints.md](auth_endpoints.md) § "Refresh cookie"). This pair is fresh and bound to the new password. Every other access and refresh token for the user — including the caller's previous access token — stops working immediately, and every personal API key they own is revoked.

---

## Active organization

`/api/profile/` accepts an optional `X-Organization-Id` header. When present and the caller is a member of that org (or is superadmin), the response includes:

- `active_organization_id`: int — echoes the header.
- `active_permissions`: object — same shape as `GET /api/permissions/me/` (is_superadmin, role, permissions).

When the header is absent OR points to an org the caller cannot access OR contains a non-integer value, both fields are `null` and the rest of the response is unchanged.

With a personal API key the header is ignored: the active organization is always the key's organization. The endpoint NEVER returns 403 for this case — it's the FE's boot endpoint and must remain reachable.

## Switching organizations (FE flow)

1. On login, call `GET /api/profile/` (no header). Read `memberships[]`.
2. Pick an active org from `memberships[]` (or remember last choice from local state).
3. Set `X-Organization-Id: <id>` as a default header on every subsequent request via your HTTP interceptor.
4. Refetch `GET /api/profile/` with the header to get `active_permissions`. Cache in FE state.
5. On org switch: update the header, refetch `/profile/`, replace cached state.
6. If a gated endpoint returns 403 `org_membership_required` mid-session (membership removed): reload the profile and switch to another available org. On 403 `organization_deactivated` (the active org was deactivated): reload the profile and switch to another available org.

See [roles_and_permissions.md](roles_and_permissions.md) for the catalog endpoint, /permissions/me/ details, and the role-list endpoints used by FE pickers.

---

## Errors

Every error follows the project envelope: one item per problem, `attr` naming the field at
fault (null for an error of the request as a whole). A submitted value is never sent back.

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "invalid",
      "detail": "This password is too short. It must contain at least 8 characters.",
      "attr": "new_password",
      "context": null
    }
  ]
}
```

| Status | Code | Meaning |
|---|---|---|
| 400 | `invalid` | One or more fields failed validation: one item in `errors[]` per problem, `attr` the field. |
| 400 | `invalid_current_password` | Step 1 received a wrong current password. |
| 400 | `invalid_password_change_ticket` | Ticket is unknown, expired, already used, or does not belong to the calling user. |
| 400 | `invalid_avatar` | Upload is not a valid JPEG or PNG. |
| 400 | `avatar_too_large` | Upload exceeds `DJANGO_AVATAR_MAX_SIZE`. |
| 400 | `tour_limit_exceeded` | The user already completed the maximum number of tours (50). |
| 404 | `preference_section_not_found` | Unknown preferences section. |
| 401 | (default DRF) | Unauthenticated. |
| 403 | — | Authenticated but lacks user context (e.g., env-seeded API key). |
| 404 | — | URL not registered (defense against stale FE that still calls `/api/auth/me/`). |
| 429 | — | Throttled. Read `Retry-After` header. |

---

## Deployment

- Under `MEDIA_URL` nginx serves only avatars. Django never serves `MEDIA_ROOT`, not even in DEBUG mode.
- Avatars are visible only to logged-in users. They are stored in the `STORAGE_BUCKET` bucket under `system/avatars/`, and nginx serves them at `/media/avatars/` only with a valid signed URL, which django_app puts in authenticated API responses (`avatar_url`). The link expires at the end of the next UTC day (24–48 h after it is issued); an image first loaded after that fails until the data is refetched, and the UI falls back to initials. A missing or wrong signature is 403, an expired one 410. django_app and nginx share the signing key `AVATAR_URL_SIGNING_SECRET` (required). `storage-init` lets nginx read that prefix without credentials (`s3:GetObject` only); storage publishes no port, so only containers in the docker network can use that. Every upload gets a new key, stored with `Cache-Control: public, max-age=31536000, immutable`. A migration clears avatars uploaded before the move to object storage (and deletes their local files); those users upload again.
- Env vars:
  - `DJANGO_PASSWORD_CHANGE_TICKET_TTL` (default `5m`)
  - `DJANGO_AVATAR_MAX_SIZE` (default `10mb`)
  - `DJANGO_AVATAR_ALLOWED_FORMATS` (default `JPEG,PNG`)
  - `DJANGO_LOGIN_THROTTLE_RATE` (shared with login; reused for password-change request)
- Redis 6.2+ required (`GETDEL` for atomic ticket consume).
- Pillow is already a Django `ImageField` dependency — no additional install. Avatar decoding is restricted to JPEG and PNG formats at the `Image.open()` level (defense in depth: the format whitelist check remains as secondary validation).
