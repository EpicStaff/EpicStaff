# Frontend Implementation Guide — Roles & Permissions

> **Audience:** Angular FE developers integrating the new RBAC permission framework.
> **Companion docs:** [`roles_and_permissions.md`](./roles_and_permissions.md) (BE reference — payload shapes, error envelopes), [`user_profile.md`](./user_profile.md) (profile endpoint, org-switch flow), [`auth_endpoints.md`](./auth_endpoints.md) § "Active-organization header".

This guide walks through everything the FE needs to wire up to make the new permission framework work in the UI. The BE is fully live; the FE deliverables below are what unblocks the user-facing surface.

---

## TL;DR — what changed and what you have to do

### What landed on the BE

- **Permission framework.** Every authenticated user has a role per organization with a permission bitmask covering 22 resource types (Organizations, Memberships, Roles, Flows, Agents, Tools, Secrets and others; the catalog has the full list) and the permissions applicable to each resource (Create / Read / Update / Delete / Export, plus Use on Secrets, Flows (running) and Conversations — the catalog's `applicable_actions` is the source of truth).
- **Active-org header.** Endpoints that need to know which workspace the caller is operating in read it from an `X-Organization-Id` request header. Missing → 400. Wrong → 403.
- **New endpoints.** Permission catalog, "what can I do here", "what can I do in each of my orgs" (`/api/permissions/me/orgs/`), role list, role detail.
- **Profile extended.** `GET /api/profile/` now echoes `active_organization_id` and `active_permissions` when the header is set — single round-trip workspace bootstrap.

### What the FE has to do

1. Wire an HTTP interceptor that attaches `X-Organization-Id` to every active-context request.
2. Bootstrap the active org on login from `/api/profile/`.`memberships[]`.
3. Cache `active_permissions` in a service (signal-based recommended) and expose a `can()` helper for UI gating.
4. Build the org switcher dropdown in the profile menu.
5. Build the Role Information modal (renders the catalog × role matrix).
6. Handle mid-session 403 `org_membership_required` (the user was removed) and 403 `organization_deactivated` (the org was deactivated) by switching to another available org.
7. Render the "no orgs yet" empty state for new users with zero memberships.

---

## Mental model — three concepts you need to internalize

### 1. Active org vs target org

There are **two** ways the BE accepts an org context:

| | Active org | Target org |
|---|---|---|
| Where it lives | `X-Organization-Id` HTTP header | URL path: `/api/admin/organizations/{id}/...` |
| What it means | "The workspace I'm currently working in" | "The specific org I'm administering right now" |
| When used | Resource lists, my permissions, profile | Admin operations on a specific org (often from cross-org admin views) |
| FE responsibility | Set once via HTTP interceptor; update on org switch | Just construct the URL — header is ignored on these endpoints |

You will **almost always** be in the "active org" case. Target-org endpoints exist so a superadmin can administer org #5 while their active workspace is org #1 — they don't have to "switch" workspaces just to rename an org.

### 2. Superadmin bypass

`is_superadmin=True` users skip every permission check on the BE. The `/api/permissions/me/` response for a superadmin is:

```json
{ "org_id": 1, "is_superadmin": true, "role": null, "permissions": "*" }
```

Notice `permissions: "*"` — a literal string, not an object. Your `can()` helper has to handle both `"*"` (allow everything) and the per-resource dict shape (check the permission list). See § "Permission state service" below.

Superadmins can set `X-Organization-Id` to **any** active org id and the BE accepts it — no membership check. This is how the admin panel lets a superadmin "look into" any org.

### 3. Zero-membership users have a valid profile

A user can exist with zero `OrganizationUser` rows — an admin created them but hasn't added them to an org yet. They can:

- Log in.
- See `/api/profile/` (memberships array is empty).
- See nothing workspace-related.

They **cannot**:

- Call `/api/permissions/me/` (returns 400 — no active org to ask about).
- Call any active-context endpoint (same — 400 without header).

UX: show the profile menu and a "waiting for an admin to add you to a workspace" empty state. Do not try to set `X-Organization-Id` until `memberships[]` is non-empty.

---

## Implementation checklist (in order)

Recommend tackling these in sequence; each one unblocks the next.

- [ ] **1.** HTTP interceptor attaches `X-Organization-Id` from a service-managed `activeOrgId` source.
- [ ] **2.** `ActiveOrgService` (or extend the existing auth service) holds `activeOrgId` as a signal. Reads / writes go through a single setter that persists to localStorage.
- [ ] **3.** Bootstrap flow: on app boot, call `/api/profile/` (no header). If `memberships[]` is empty → empty-state page. Otherwise: pick last-active from localStorage if still a member, else first membership. Set `activeOrgId`. Refetch `/api/profile/` (now with header).
- [ ] **4.** `PermissionsService` caches `active_permissions` from the second `/api/profile/` call. Exposes `can(resourceType, action) → boolean`.
- [ ] **5.** Wire `*ngIf="permissions.can('flows', 'create')"` (or the `*appHasPermission` structural directive) on every UI element that creates/edits/deletes resources.
- [ ] **6.** Org switcher dropdown component in the profile menu. On change, update `activeOrgId`, refetch profile, replace cached permissions, re-enter the current page so its data follows the new org.
- [ ] **7.** Global HTTP error interceptor: on `403 org_membership_required`, reload the profile and switch to another available org; on `403 organization_deactivated`, reload the profile and the org list, switch to another available org and show one toast: "Organization <name> has been deactivated. You have been switched to <other>." When no org remains, the second sentence is left out and the user lands on the unassigned page; on `403 permission_denied`, show "you don't have access to this action" toast.
- [ ] **8.** Role Information modal: fetch `GET /api/permissions/catalog/` once at app boot (cache forever), fetch `GET /api/admin/roles/{id}/` when modal opens, render the matrix.
- [ ] **9.** Optional now / required later: superadmin "all orgs" view in the admin panel uses the cross-org `/api/admin/...` endpoints instead of the active-org header.

---

## Section 1 — HTTP interceptor for `X-Organization-Id`

Angular 22 functional interceptor (preferred over class-based for new code):

```typescript
// active-org.interceptor.ts
import { HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { ActiveOrgService } from './active-org.service';

export const activeOrgInterceptor: HttpInterceptorFn = (req, next) => {
  const activeOrg = inject(ActiveOrgService);
  const orgId = activeOrg.activeOrgId();

  // Don't attach to /api/auth/* — these endpoints never use an active org.
  // Don't attach to /admin/* — cross-org: the org is in the path, query or body.
  // (PATCH /api/admin/organizations/settings/ needs the header; the app doesn't call it.)
  // Don't attach to /permissions/me/orgs/ — it covers every org of the caller.
  // For everything else, attach if we have a value.
  if (orgId && !shouldSkip(req.url)) {
    req = req.clone({
      setHeaders: { 'X-Organization-Id': String(orgId) },
    });
  }
  return next(req);
};

function shouldSkip(url: string): boolean {
  return (
    url.includes('/api/auth/') ||
    url.includes('/admin/') ||
    url.endsWith('/permissions/me/orgs/')
  );
}
```

Register in `app.config.ts`:

```typescript
provideHttpClient(withInterceptors([activeOrgInterceptor, /* others */])),
```

**Why a skip-list?** The header is harmless on endpoints that ignore it, but skipping is cleaner and avoids accidental coupling.

---

## Section 2 — `ActiveOrgService`

Single source of truth for the active org id. Signal-based for modern Angular 22:

```typescript
// active-org.service.ts
import { Injectable, signal } from '@angular/core';

const STORAGE_KEY = 'epicstaff.activeOrgId';

@Injectable({ providedIn: 'root' })
export class ActiveOrgService {
  private readonly _activeOrgId = signal<number | null>(null);
  readonly activeOrgId = this._activeOrgId.asReadonly();

  constructor() {
    const cached = localStorage.getItem(STORAGE_KEY);
    if (cached) {
      const parsed = Number(cached);
      if (Number.isFinite(parsed)) this._activeOrgId.set(parsed);
    }
  }

  set(orgId: number | null): void {
    this._activeOrgId.set(orgId);
    if (orgId === null) {
      localStorage.removeItem(STORAGE_KEY);
    } else {
      localStorage.setItem(STORAGE_KEY, String(orgId));
    }
  }
}
```

**Don't** read `activeOrgId` directly from `localStorage` anywhere else — always go through the service so the signal stays the source of truth.

---

## Section 3 — Bootstrap flow

Runs on app boot (or after login). Two-phase: profile without header, then profile with header.

```typescript
// auth-bootstrap.service.ts
async bootstrap(): Promise<BootstrapResult> {
  // Phase 1: profile without header. Lists memberships.
  const initial = await firstValueFrom(
    this.http.get<ProfileResponse>('/api/profile/')
  );

  if (initial.memberships.length === 0) {
    return { state: 'no-memberships', profile: initial };
  }

  // Phase 2: pick active org.
  const cachedId = this.activeOrg.activeOrgId();
  const stillValid =
    cachedId !== null &&
    initial.memberships.some((m) => m.organization.id === cachedId);
  const targetId = stillValid ? cachedId! : initial.memberships[0].organization.id;
  this.activeOrg.set(targetId);

  // Phase 3: refetch profile WITH header (interceptor attaches it).
  const full = await firstValueFrom(
    this.http.get<ProfileResponse>('/api/profile/')
  );

  // active_permissions is embedded; cache it.
  this.permissions.setActivePermissions(full.active_permissions);

  return { state: 'ready', profile: full };
}
```

**Special case**: the cached `activeOrgId` is for an org the user is no longer a member of (admin removed them). The `stillValid` check above falls back to their first current membership. If you want to surface this ("you were removed from Acme Inc"), keep the cached id around and diff against the new profile to detect the change.

---

## Section 4 — `PermissionsService` + `can()` helper

```typescript
// permissions.service.ts
import { Injectable, signal } from '@angular/core';

export type ActionCode =
  | 'create' | 'read' | 'update' | 'delete'
  | 'export'
  | 'use';  // secrets, flows (running, trigger nodes), chats (operator actions)

export type ResourceCode =
  | 'organizations' | 'memberships' | 'roles' | 'api_keys'
  | 'audit' | 'user_audit' | 'dashboard'
  | 'flows' | 'agents' | 'tools' | 'surfaces' | 'knowledge_sources'
  | 'files' | 'projects' | 'key_value_tables' | 'venvs' | 'custom_libraries' | 'chats'
  | 'llm_configs' | 'secrets' | 'voice' | 'webhooks';

export interface ActivePermissions {
  is_superadmin: boolean;
  role: { id: number; name: string } | null;
  permissions: '*' | Record<string, string[]>;
}

@Injectable({ providedIn: 'root' })
export class PermissionsService {
  private readonly _active = signal<ActivePermissions | null>(null);
  readonly active = this._active.asReadonly();

  setActivePermissions(p: ActivePermissions | null): void {
    this._active.set(p);
  }

  /** Returns true iff the current user can perform `action` on `resource`
   *  in the active org. Superadmin always returns true. No active org → false. */
  can(resource: ResourceCode, action: ActionCode): boolean {
    const p = this._active();
    if (p === null) return false;
    if (p.is_superadmin) return true;
    if (p.permissions === '*') return true; // defensive — superadmin envelope
    const actions = p.permissions[resource];
    return Array.isArray(actions) && actions.includes(action);
  }

  get isSuperadmin(): boolean {
    return this._active()?.is_superadmin === true;
  }

  get roleName(): string | null {
    return this._active()?.role?.name ?? null;
  }
}
```

### Using `can()` in templates

```html
<!-- show "+ New flow" button only if user can create flows -->
<button *ngIf="permissions.can('flows', 'create')" (click)="createFlow()">
  + New flow
</button>

<!-- gray-out a delete action when the user lacks the permission -->
<button
  [disabled]="!permissions.can('flows', 'delete')"
  (click)="deleteFlow()"
>
  Delete
</button>
```

### A structural directive (optional, syntactic sugar)

```typescript
@Directive({ selector: '[appHasPermission]' })
export class HasPermissionDirective {
  private readonly tpl = inject(TemplateRef<unknown>);
  private readonly vcr = inject(ViewContainerRef);
  private readonly perms = inject(PermissionsService);

  @Input() set appHasPermission(value: [ResourceCode, ActionCode]) {
    this.vcr.clear();
    if (this.perms.can(value[0], value[1])) {
      this.vcr.createEmbeddedView(this.tpl);
    }
  }
}
```

Template:

```html
<button *appHasPermission="['flows', 'create']">+ New flow</button>
```

**Hide vs disable** — rule of thumb:

- **Hide** primary actions (create button, settings menu items) the user has no permission for. Don't leave them around as visual noise.
- **Disable** secondary actions inside an already-visible context (a "Delete" button in a row's action menu) so the user understands the option exists but they can't use it. Tooltip explaining why is a nice touch.

### One item: `canOnEntity`

For flows, agents, tools, knowledge sources, secrets and files, `can()` only says that the role holds the permission on **at least one** item. A button that acts on one item asks for that item:

- in code: `canOnEntity(item, ActionCode.Update, permissions, ResourceCode.Flows)` (`shared/utils/entity-actions.util.ts`);
- in a template: `*appHasEntityAction="[flow, ActionCode.Update, ResourceCode.Flows]"` (`HasEntityActionDirective`).

Both read the item's `entity_actions_allowed` and fall back to `can()` when the item has none. Create is a question about the whole type: ask it with `can()`.

---

## Section 5 — Org switcher

Lives in the profile menu (bottom-left, per design). Renders `memberships[]` from `/api/profile/`. Logic:

```typescript
async switchOrg(newOrgId: number): Promise<void> {
  if (newOrgId === this.activeOrg.activeOrgId()) return;
  this.activeOrg.set(newOrgId);
  // Refetch profile with the new header so we get fresh active_permissions.
  const profile = await firstValueFrom(
    this.http.get<ProfileResponse>('/api/profile/')
  );
  this.permissions.setActivePermissions(profile.active_permissions);
  // Re-enter the current page, so its guards and data follow the new org.
  this.orgSwitchNavigation.reenterAfterOrgSwitch();
}
```

**Single-org case**: `memberships.length === 1` → render the org name as a static label, not a dropdown.

**Inactive org currently active** (deactivated by superadmin mid-session): the next gated request returns `403 organization_deactivated`. Handle it in the error interceptor (Section 7) — reload the profile and the org list, switch to another available org and show one toast: "Organization <name> has been deactivated. You have been switched to <other>." When no org remains, the second sentence is left out and the user lands on the unassigned page.

---

## Section 6 — Role Information modal

Two requests:

1. `GET /api/permissions/catalog/` — once at app boot. Cache forever (it's static). Returns `actions[]` + `resource_types[]` with `applicable_actions` per resource.
2. `GET /api/admin/roles/{id}/` — when the modal opens for a specific role. Returns the role's `permissions[]` (array of `{resource_type, actions[]}`).

Render the matrix by merging:

```typescript
function renderMatrix(catalog: Catalog, role: Role): Cell[][] {
  return catalog.resource_types.map((rt) => {
    const roleEntry = role.permissions.find((p) => p.resource_type === rt.code);
    return catalog.actions.map((action) => {
      const applicable = rt.applicable_actions.includes(action.code);
      if (!applicable) return { kind: 'dash' };           // render "—"
      const checked = roleEntry?.actions.includes(action.code) ?? false;
      return { kind: 'checkbox', checked };
    });
  });
}
```

**Built-in Superadmin row is special** — the BE returns it with empty `permissions: []` because superadmin authority is the user flag, not the bitmask. Detect by `is_built_in && name === 'Superadmin'` and render every applicable cell as checked.

**`assigned_count` / `assigned_by_org`** — `assigned_count` is how many people hold the role in the organizations the response covers, and `assigned_by_org` is that figure per organization (ordered by name, case-insensitively; organizations with no holders omitted). Render the total in the Members column and the breakdown in a tooltip or popover. A custom role has at most one entry — its own organization, omitted entirely when the role has no holders; a built-in role has one per organization in scope, so the total is a sum across organizations. Both respond to the organization filter — send `?org_ids=` and the numbers narrow with it. The **Superadmin** row always reports `0` and `[]`: superadmin authority is the account flag, not a membership row, so render no number there.

---

## Section 7 — Error handling

The new error envelope codes you need to handle:

| Code | Status | When | UI response |
|---|---|---|---|
| `org_context_required` | 400 | `X-Organization-Id` missing or non-integer on a header-required endpoint | Should not happen — your interceptor sets it. If it does, you have a bug (calling a gated endpoint before bootstrap completes). Log + crash to surface fast. |
| `org_membership_required` | 403 | Active org is one the user is no longer a member of (admin removed them) | Show the server's message as a toast, reload the profile and switch to another available org: "You have been switched to <other>.", or "You no longer belong to any organization." when none remains. |
| `organization_deactivated` | 403 | The organization the request names (the active org in `X-Organization-Id`, or an `org_id` in the body) was deactivated; the user is still a member of it (or is superadmin). A non-member gets `org_membership_required` instead | Reload the profile and the org list, switch to another available org. One toast: "Organization <name> has been deactivated. You have been switched to <other>." Without the second sentence, and to the unassigned page, when no org remains. |
| `permission_denied` | 403 | User lacks the permission for the action they attempted | Show the server's message as a toast, reload the user's permissions and re-enter the current page. Plus your UI should have hidden/disabled the action — this 403 indicates a UI-gating bug you should track. |
| `trigger_nodes_require_use_permission` | 403 | A caller without Run on the flow creates or changes a trigger node (Webhook / Telegram / Schedule), by a bulk save (`POST graphs/{id}/save/`) or the trigger node endpoints; or changes a webhook trigger, or a secret's value, that trigger nodes of flows without Run use. Deleting a trigger node needs only Edit on the flow. Nothing is saved. | `forbiddenInterceptor` shows the server's sentence with the refused flows (`formatDeniedEntitiesMessage`) as an error toast and reloads nothing: the role did not change. `context` holds `denied_entities`, `has_hidden_denied_entities` and `more_denied_count`. |
| `entity_permission_denied` | 403 | The user can view the item but lacks the permission on it. | `forbiddenInterceptor` shows the sentence and the items as an error toast; nothing is reloaded. |
| `permission_escalation_denied` | 403 | A role save or assignment gives more than the caller holds. | The role dialog shows it; `context` names up to 20 of the items the caller can view. |
| `org_save_in_progress` | 409 | Another permission-checked save of the organization held the lock for 10 s. Nothing is saved. | `saveInProgressInterceptor` shows a warning toast; keep the unsaved state. |
| `flow_with_trigger_nodes_requires_use_permission` | 403 | A caller without Run (on the target flow for a restore, a partial import or a replacing import; in the future flow permissions for a copy, an import that creates a flow, or a new flow from a version) copies (`POST graphs/{id}/copy/`), imports (`POST graphs/import/`, including `replace_existing`), partially imports (`POST graphs/{id}/partial-import/`), restores a version of (`POST graph-versions/{id}/restore/`) or creates a new flow from a version of (`POST graph-versions/{id}/create-graph/`) a flow whose source contains trigger nodes. Nothing is created or restored. | A business rule, not stale permissions: the code is in `forbiddenInterceptor`'s business-rule list, so no permission refresh and no toast. `UsePermissionRefusalService` shows an OK-only warning dialog with its own text per operation ("This flow contains trigger nodes (Webhook, Telegram, Schedule).", with "Copying it requires the Run permission on flows." as the caution) and the operation ends silently (no success or error toast, no navigation). Unpacking a subflow in the editor follows the same rule without a backend round trip: for a user without Run on the flow, a subflow with trigger nodes is refused with the same OK-only dialog before anything is asked or changed. |
| `built_in_role_immutable` | 403 | Tried to edit/delete a built-in role (Superadmin, Org Admin, Member, Viewer) | The role-detail modal should never offer edit/delete for `is_built_in=true` rows. If you see this, fix the modal. |
| `not_authenticated` | 401 | Token expired / missing | Existing auth-refresh logic. |

**Editing a webhook trigger without Run on its flows.** The Edit button on the Webhook Triggers settings page is shown to anyone with `webhooks:update`, and the dialog always opens. The backend checks Run on every flow that uses the trigger when the dialog is saved, and refuses with `trigger_nodes_require_use_permission`. `forbiddenInterceptor` shows the refusal as a toast that names the flows; the dialog stays open and nothing is saved.


Global HTTP interceptor sketch (the real one is `core/interceptors/forbidden.interceptor.ts`, with `CurrentUserRefreshService` doing the work):

```typescript
export const errorInterceptor: HttpInterceptorFn = (req, next) => {
  return next(req).pipe(
    catchError((err: HttpErrorResponse) => {
      // The code of the first `{code, detail, attr, context}` item of the error envelope.
      const code = extractErrorCode(err);
      if (err.status === 403 && code === 'org_membership_required') {
        // Show the server's message, reload the profile, switch to another available org.
      } else if (err.status === 403 && code === 'organization_deactivated') {
        // Reload the profile, switch to another available org, one toast naming both.
      } else if (err.status === 403 && code === 'permission_denied') {
        // Show the server's message, reload the permissions, re-enter the page.
      } else if (err.status === 400 && code === 'org_context_required') {
        // Bug: a gated call slipped through before bootstrap.
        console.error('Missing X-Organization-Id on', req.url);
      }
      return throwError(() => err);
    })
  );
};
```

---

## Section 8 — Endpoint reference (FE-side)

Full payload shapes in [`roles_and_permissions.md`](./roles_and_permissions.md). Below is the FE integration view.

### `GET /api/permissions/catalog/`

- **When to call:** once at app boot, cache forever. The catalog is static; it only changes on BE deploys.
- **No header required.**
- **Use it to:** render the Role Information matrix (rows + columns + applicable cells).

### `GET /api/permissions/me/`

- **When to call:** rarely directly — `/api/profile/` already embeds the same payload in `active_permissions`. Use this endpoint if you specifically want to refresh permissions without refetching the whole profile (e.g., long-running sessions after admin role changes).
- **Header required:** `X-Organization-Id`.
- **Use it to:** drive `can()` checks.

### `GET /api/admin/roles/`

- **When to call:** when populating a role-picker dropdown (e.g., "assign role" UI) for the active workspace.
- **No header required.** Name the organizations in the query, as comma-separated ids:
  - `?org_ids=1,2` — custom roles of these organizations only. Without it, custom roles of every organization where the caller can read roles.
  - `?assignable_org_ids=1,2` — the same scope, and only the roles the caller may assign there. Use this one for a role picker. It replaces `?org_ids=` when both are sent.
  - An organization where the caller cannot read roles → `403` for the whole request.
- **Returns:** the built-in roles, plus the custom roles of those organizations. With `?assignable_org_ids=` both lists hold only roles the caller may assign; send one id, because a built-in role assignable in any one of several is returned. A superadmin gets no such filtering.

### `GET /api/admin/roles/{id}/`

- **When to call:** when the Role Information modal opens.
- **No header required** — the role row carries `org_id` and the BE self-resolves access.

### `GET /api/admin/roles/{id}/entity-permissions/`, `…/entity-permissions/files/`

- **When to call:** when the role editor expands a resource type: the items of one kind, or the direct children of a folder, each with the role's permissions on it. For a role that does not exist yet, use `/api/admin/roles/entity-permissions/` and `…/files/`. See [`roles_and_permissions.md`](./roles_and_permissions.md).

### `GET /api/profile/` (extended)

- **When to call:** on every workspace bootstrap and after every org switch.
- **Header behavior:**
  - No header → returns profile with `active_organization_id: null`, `active_permissions: null`. Safe for zero-membership users.
  - Header with valid org you're a member of → embedded `active_organization_id` and `active_permissions`.
  - Header with an org you can't access → fields are `null` (NOT 403). This is the only endpoint with this soft-fail behavior.

### `/api/admin/memberships/...` (membership management)

- The nested `/api/admin/organizations/{org_id}/users/...` surface (and the
  batch `assign-users`) has been **replaced** by the flat, cross-org
  `/api/admin/memberships/` surface (org is data, not a URL segment). See
  [`user_management.md`](./user_management.md) for the full contract.

---

## Section 9 — Common pitfalls

| Pitfall | Why it bites | Fix |
|---|---|---|
| Calling `/api/permissions/me/` without setting the header | 400 `org_context_required`. Easy to miss in test envs. | Always go through `bootstrap()` first. The interceptor is the single point that knows the header. |
| Setting `X-Organization-Id` in component code | Bypasses the interceptor — sets it once on one request, then loses it. Inconsistent state. | Only `ActiveOrgService.set()` writes the active org. Never `headers.set('X-Organization-Id', ...)` by hand. |
| Treating `permissions: '*'` as a dict | `for (const k in permissions.permissions)` iterates string characters. Crash. | Check `permissions === '*'` (or `is_superadmin === true`) **before** indexing. The `can()` helper already does this. |
| Hiding admin endpoints by checking role name (`role.name === 'Org Admin'`) | Custom roles have different names but can hold the same permissions. Breaks the gate. | Check the permission, not the role name. `permissions.can('memberships', 'update')` not `roleName === 'Org Admin'`. |
| Caching active permissions across org switches without resetting | User switches from Org Admin context to Member context but UI still shows admin buttons. | Always call `permissions.setActivePermissions(...)` with the fresh value (or `null`) after every org switch. |
| Showing the org switcher dropdown to single-membership users | Looks busy / confusing. | If `memberships.length === 1`, render the name as static text. |
| Not handling the zero-membership user | A logged-in user with no org gets a broken workspace screen. | Detect `memberships.length === 0` after the first `/api/profile/` call and render the empty state. |
| Refreshing tokens but forgetting that permissions might have changed | User's role got upgraded by admin mid-session but UI still gates as old role. | After token refresh in long-lived sessions, optionally call `/api/permissions/me/` to refresh. Or just refetch `/api/profile/` periodically. |

---

## Section 10 — End-to-end walkthrough

A typical session, start to finish:

1. **App loads, no token yet.** Router redirects to `/login`.
2. **User logs in.** `POST /api/auth/login/` returns the access token (kept in memory) and sets the refresh token as an HttpOnly cookie.
3. **Bootstrap kicks off.** `bootstrap()` calls `GET /api/profile/` (no header — interceptor skips because `activeOrgId` is null).
4. **Profile returns with `memberships[]`.** Let's say the user has 2 memberships: `[{org: Acme, role: Org Admin}, {org: Beta, role: Member}]`. localStorage has `activeOrgId=5` (Beta's id) from last session. Still valid → set to 5.
5. **Refetch profile with header.** Interceptor now attaches `X-Organization-Id: 5`. Response includes `active_organization_id: 5`, `active_permissions: {role: {name: "Member"}, permissions: {...}}`.
6. **Permissions service caches the matrix.** UI gating signals fire — `can('flows', 'create')` returns true (Member can create flows).
7. **Router navigates to the first page the user can open.** On the flows page, the interceptor attaches `X-Organization-Id: 5` to `GET /api/graphs/`, which returns Beta's flows.
8. **User clicks org switcher, selects Acme.** `switchOrg(acmeId)` updates `activeOrgId`, refetches profile, replaces cached permissions (now Org Admin → can do more). Router re-enters the current page.
9. **An admin (in another tab) deactivates Acme.** Next gated request returns `403 organization_deactivated`. The app reloads the profile, switches to Beta and shows "Organization Acme has been deactivated. You have been switched to Beta."
10. **User keeps working in Beta.** Acme is no longer in the org switcher.

---

## Appendix — Type definitions

Drop these into a shared `permissions.types.ts`:

```typescript
export type ActionCode =
  | 'create' | 'read' | 'update' | 'delete'
  | 'export'
  | 'use';  // secrets, flows (running, trigger nodes), chats (operator actions)

export type ResourceCode =
  | 'organizations' | 'memberships' | 'roles' | 'api_keys'
  | 'audit' | 'user_audit' | 'dashboard'
  | 'flows' | 'agents' | 'tools' | 'surfaces' | 'knowledge_sources'
  | 'files' | 'projects' | 'key_value_tables' | 'venvs' | 'custom_libraries' | 'chats'
  | 'llm_configs' | 'secrets' | 'voice' | 'webhooks';

export interface CatalogResponse {
  actions: { code: ActionCode; label: string; bit: number }[];
  resource_types: {
    code: ResourceCode;
    label: string;
    group: 'admin' | 'workspace' | 'config';
    description: string;
    applicable_actions: ActionCode[];
    entity_actions: ActionCode[];  // what a rule on one item may hold; [] without item rules
    platform_actions: ActionCode[];   // superadmin-only, never grantable; [] for most resources
    recommended_with: Record<string, { resource_type: ResourceCode; action: ActionCode }[]>;
  }[];
}

export interface ActivePermissions {
  is_superadmin: boolean;
  role: { id: number; name: string } | null;
  permissions: '*' | Record<ResourceCode, ActionCode[]>;
}

export interface PermissionsMeResponse {
  org_id: number;
  is_superadmin: boolean;
  role: { id: number; name: string } | null;
  permissions: '*' | Record<ResourceCode, ActionCode[]>;
}

export interface RoleAssignmentByOrg {
  org: { id: number; name: string };
  count: number;
}

export interface RoleResponse {
  id: number;
  name: string;
  description: string | null;
  is_built_in: boolean;
  scope: 'global' | 'org';   // 'global' for Superadmin only
  org_id: number | null;
  org: { id: number; name: string } | null;   // null for built-in roles
  assigned_count: number;
  assigned_by_org: RoleAssignmentByOrg[];
  permissions: {
    resource_type: ResourceCode;
    actions: ActionCode[];
  }[];
}

export interface MembershipNested {
  id: number | null;          // null for a superadmin, who has no membership rows
  organization: { id: number; name: string; is_active: boolean };
  role: { id: number; name: string };
  joined_at: string | null;   // null for a superadmin
}

export interface ProfileResponse {
  id: number;
  email: string;
  display_name: string | null;
  avatar_url: string | null;
  is_superadmin: boolean;
  is_active: boolean;
  last_login: string | null;
  created_at: string;
  updated_at: string;
  memberships: MembershipNested[];
  active_organization_id: number | null;
  active_permissions: ActivePermissions | null;
  completed_tours: string[];
  custom_shortcuts: object;   // { custom, overrides }
  preferences: object;        // one object per preference section, see user_profile.md
}
```

---

## Glossary

- **Active org** — the workspace the user is currently working in. Lives in `X-Organization-Id` header. One value at a time.
- **Target org** — the org being administered, may differ from active org. Lives in URL path (`/api/admin/organizations/{id}/...`).
- **Built-in role** — Superadmin / Org Admin / Member / Viewer. Immutable (cannot be edited or deleted via API). `is_built_in=true` in role responses.
- **Custom role** — org-scoped, editable. Listed next to the built-ins in `/api/admin/roles/`.
- **Permission bitmask** — internal storage. Each permission is a bit (create=1, read=2, update=4, delete=8, ...). FE never sees the integer; only permission-code arrays.
- **Catalog** — the static taxonomy of resource types × applicable permissions. Source of truth for "which cells of the matrix are valid".
- **Effective permissions** — the resolved set of permissions for a (user, org) pair after applying role bitmasks. Returned as either `"*"` (superadmin) or a `Record<ResourceCode, ActionCode[]>` (everyone else).

---

## Questions / contact

BE behavior questions → check the companion reference doc [`roles_and_permissions.md`](./roles_and_permissions.md). Stuck on something not covered there? File an issue and tag the RBAC owner.
