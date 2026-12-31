# Add plugins to an organization

A plugin a SuperAdmin installed can be added to an organization in two ways: by a SuperAdmin, in
the plugin's Grants table, or by the organization's own admins, from the **Plugin store**. Members
who cannot add a plugin can ask their admins for it by email. This page is for SuperAdmins and Org
Admins; the plugin platform must be on ([Enable the plugin platform](enable-plugins.md)), and the
plugin must be installed, from a market source ([Add a market source](add-a-market-source.md)) or
from an upload.

Adding a plugin to an organization from the Store is the same grant a SuperAdmin makes: the
plugin gets a service account in the organization with its declared access, its install hook runs
there, and its members find it in the Apps list. Removing it is a suspension: nothing is deleted
until the grace period ends ([The plugin lifecycle](../explanation/lifecycle.md)).

## Who can do what

What a person may do is decided in the organization they are working in, by their role there.
The right that counts is **Edit** on **Organizations** in the Roles matrix
(`organizations: update`): among the built-in roles, only Org Admin has it, and a custom role that
has it is treated the same.

| Who, in the organization they work in | Browse the Store | Add, remove, add back | Add back after a SuperAdmin's suspension | Request |
|---|---|---|---|---|
| SuperAdmin | Yes, also outside any organization | Yes | Yes | No: they add it |
| Org Admin | Yes | Yes | No | No: they add it |
| A custom role with Edit on Organizations | Yes | Yes, within [the access ceiling](#the-access-ceiling) | No | No: they add it |
| Member, Viewer, or a custom role without it | Yes | No | No | Yes |
| Someone naming an organization they are not a member of, or a deactivated organization | No: refused, with nothing shown | No | No | No |

Only a SuperAdmin installs a plugin on the deployment, updates it, or deletes an organization's
data at once ("Delete data…" in the Grants table). Everything on this page needs a person signed in
to EpicStaff: API keys, a SuperAdmin's included, and plugins' own credentials are refused.

The Store shows each person only the buttons they may use: EpicStaff works them out with the same
rules it enforces when a button is pressed.

## What the Store shows for your organization

Each plugin in the Store, on its card and on its page, carries its status in the organization you
are working in:

| Badge | What it means |
|---|---|
| **Available** | The plugin is installed and running, and your organization does not have it. An admin can add it; anyone else can request it |
| **Added** | Your organization has the plugin. Its page may say **Being added…** while its install hook runs, or **Setup failed — ask your SuperAdmin** when the hook failed (a SuperAdmin retries it) |
| **Update pending** | Your organization has the plugin, and a newer version is on its way: it is being installed, for the whole deployment or in your organization; its upgrade failed; or the plugin's source offers a newer version, which its next sync installs by itself or which waits for a SuperAdmin. See [The version on its way](#the-version-on-its-way) |
| **Revoked by market** | Your organization has the plugin, and the market it was installed from revoked the version it runs. The page gives the market's reason, and the version that replaces it when there is one. The plugin keeps running until a SuperAdmin acts ([A revoked version you run](add-a-market-source.md#a-revoked-version-you-run)) |
| **Suspended** | The plugin is suspended in your organization, or its data is being deleted. The page says why: **Removed — data kept until** a date (an admin of your organization removed it), **Suspended by a SuperAdmin** (in the Grants table or from the Store), **Plugin uninstalled**, or **Deleting data** |
| No badge | The plugin is not installed on this deployment, is installed from another source than this listing's, or is not running (stopped for an upgrade, failed, uninstalled or being deleted) and your organization does not have it |

**Revoked by market** wins over **Update pending**: a revoked version that has a replacement shows
as revoked, with the replacement.

Without an organization (a SuperAdmin outside any), the Store shows no status. The **In my
organization** filter keeps the plugins in your organization's Apps list.

A plugin is shown with these buttons only on the listing of the source it is installed from. On
the listing of any other source with the same plugin id, the page says `Installed from <source>.`,
with the link **Open that listing** to add or request it there ([The same plugin in two
sources](add-a-market-source.md#the-same-plugin-in-two-sources)).

### The version on its way

Whenever the plugin is moving to another version, the page names that version and why, whatever
the badge (a revoked plugin with an update coming shows both):

| The page says | When |
|---|---|
| `Version <X> is on its way` | The upgrade runs: for the whole deployment, or your organization's step of it |
| `Moving to version <X> failed — ask your SuperAdmin` | Your organization's upgrade step failed, or the plugin's upgrade failed. Your organization's own failure is the one shown when both apply |
| `Version <X> installs automatically on a coming sync` | The plugin's source offers the version and updates its plugins by itself ([Update policy](add-a-market-source.md#update-policy)) |
| `Version <X> waits for your SuperAdmin` | The plugin's source offers the version, and no SuperAdmin has taken it yet |

Nothing is said while the plugin is suspended in your organization or its data is being deleted.

## Add a plugin

**Add to organization…** on the plugin's page opens `Add <plugin> to <organization>`, which
shows the version this EpicStaff runs, which may be older than the Store's latest:

- the review warnings, and what the plugin can do in your organization: its access to EpicStaff,
  the internet hosts it reaches, and whether it keeps data in a database of its own;
- **Permissions for people**: what Org Admin, Member and Viewer get in it, the manifest's
  defaults ([Give people permissions](../how-to/user-permissions.md#who-gets-what)), with
  **Built-in roles get these defaults, which no organization can change.**;
- **Custom roles get no access until you set it in Roles**, with a link to Roles for those who
  may edit roles (others read **…until someone who can edit roles sets it in Roles**).

**Add to organization** adds the plugin at once. With an install hook, the plugin shows **Being added…** until
the hook has run, and only then opens for people; without one, it is ready straight away. The
Apps list shows it after the change, to everyone whose role gives View on it.

A plugin that is not running, or that your organization already has, cannot be added
(`plugin_not_running`, `plugin_already_granted`). A plugin your organization had and removed is
added back instead ([Remove a plugin](#remove-a-plugin)). The rule is the plugin's state, not where
it came from: [the API](#the-api) adds any installed, running plugin, an uploaded one included,
since a SuperAdmin reviewed every package before approving it. The Store shows the button only on
a listing, though ([A plugin no Store page shows](#a-plugin-no-store-page-shows)).

### The access ceiling

Adding a plugin gives its backend the access its manifest declares, on every item of that type in
the organization, for example `flows: delete`. So EpicStaff checks that the future permissions of
the adder's own role in the organization include every permission the plugin declares. Permissions
set on single items are not compared, in either direction.

The built-in Org Admin holds every permission a plugin can declare, so it always passes. The ceiling
binds a custom role with Edit on Organizations that lacks some access the plugin declares, for
example a role that may edit the organization but not delete flows, adding a plugin that declares
`flows: delete`. The page then says so before anything is pressed, `This plugin needs access your
role doesn't have (<resource types>); ask a SuperAdmin.`, and does not offer **Add to
organization…**. A request that tries anyway is refused with `403 permission_escalation_denied`.
SuperAdmins are never held by the ceiling. Adding a removed plugin back checks it again, against
the version installed now, which may declare more than it did when the plugin was first added.

The ceiling applies to adding and adding back only. When a SuperAdmin approves a new version that
declares more access, every organization that has the plugin gets that access with the upgrade:
that is the SuperAdmin's review ([Compatibility and
versioning](../reference/compatibility-and-versioning.md#what-needs-the-superadmins-approval)).

## Remove a plugin

**Remove from organization…** opens `Remove <plugin> from <organization>`, with the preview a
SuperAdmin sees before suspending a plugin ([The preview](../explanation/lifecycle.md#the-preview)):
what the plugin owns in your organization, your organization's flows that will stop, the running
sessions that will be stopped, the triggers, realtime agents and voice channels that will be
refused, and the date until which the data is kept.

The preview names only what you may read in the organization. A list you cannot read shows its
total but no names: flows, running sessions and triggers need View on Flows (`flows: read`),
realtime agents View on Agents (`agents: read`), and voice channels View on Voice
(`voice: read`). The default-model settings that point at the plugin's configurations are left
out unless you may read LLM configurations.

**Remove from organization** suspends the plugin in your organization, as a SuperAdmin's
suspension does
([What a suspension stops](../explanation/lifecycle.md#what-a-suspension-stops)): it leaves the
Apps list, its keys stop working, and runs that use what it owns are refused. Its data is kept
for `PLUGINS_GRACE_PERIOD_DAYS` (30 by default), and the page shows **Removed — data kept until**
that date. **Add back…** before then restores everything, after the same confirmation as
adding it; after it, EpicStaff deletes the plugin's
data in the organization, and the plugin can be added again as new.

Deleting the data before the date stays with SuperAdmins ("Delete data…" in the Grants table).

### A SuperAdmin's suspension binds the organization

A grant remembers why it is suspended, and the Grants table shows it:

| Suspended by | Grants table | Who may resume it |
|---|---|---|
| An admin of the organization, removing it from the Store | Removed by the organization | The organization's admins, from the Store, and SuperAdmins |
| A SuperAdmin, in the Grants table or from the Store | Suspended | SuperAdmins only |
| Uninstalling the plugin | Suspended (plugin uninstalled) | Nobody: reinstalling the plugin resumes it |

So when a SuperAdmin suspends a plugin in an organization, for example after a market revoked the
version it runs, the organization's admins cannot undo it, wherever the SuperAdmin did it: the Store shows **Suspended by a
SuperAdmin** without **Add back…**, and a request to resume it is refused with
`409 grant_suspended_by_superadmin` ("A Superadmin suspended this plugin in your organization, so
only a Superadmin can turn it back on."). A SuperAdmin resumes it in the Grants table, or from the Store
in that organization.

## Request a plugin

A person who may not add plugins sees **Request** on an **Available** plugin. It asks first,
`Email your organization's admins asking them to add <plugin>? They'll see your name and email.`,
and **Send request** emails their organization's admins, asking them to add it.

**Who is emailed.** Every active member of the organization whose role has Edit on Organizations
and who has an email address, the requester aside: exactly the people who can add the plugin. Each
gets a message of their own. SuperAdmins are not emailed as such; one whose membership in the
organization has such a role is, like any admin. When nobody qualifies, the request is refused with
`409 plugin_request_no_recipient`, and the page says so beforehand instead of offering
**Request**: **Your organization has no admin with an email address.** EpicStaff does not email
SuperAdmins instead.

**What the email says.** It names the requester by their email address, which EpicStaff knows,
not by a name they chose. Its subject is `EpicStaff: <requester email> asks to add <plugin> to
<organization>`. It opens with `<requester email> asks you to add the plugin <plugin> to the
organization <organization>.`, then lists:

- the plugin, by name and id;
- the market source: its name, `a market source that has since been removed (<url>)`, or
  `none (installed from an uploaded package)`;
- `Requested by: <requester email>`;
- `Display name (chosen by the requester, not checked): <name>`, cut to 64 characters with `…`;
- the organization, and when the request was made.

It links to the plugin's page in the Store (`switch to <organization> first if you belong to
several organizations`), says "If you can't add it, ask your Superadmin.", and ends with why the
admin got it and the once-a-day rule. A request carries no message of the requester's own: the
email holds only what EpicStaff knows, and the display name is the only text the requester chose,
labelled as such and cut short, so a request cannot be used to send the admins a message of
someone's choosing ([A plugin request shows who
asked](../explanation/accepted-risks.md#a-plugin-request-shows-who-asked)).

**How often.** Requests are limited so that admins are not flooded:

- A person can request the same plugin in an organization once every 7 days. Until then the page
  offers no **Request** and says `You asked on <date>; you can ask again on <date>.` A
  request sooner is refused with `429 plugin_request_too_soon` (`You asked for this plugin on
  <time>. You can ask again from <time>.`), with `next_request_at` and `Retry-After`.
- A person can send at most 10 requests in an organization within 24 hours, across plugins. The
  page does not show this limit in advance; the eleventh is refused with the same code (`You can
  send at most 10 plugin requests a day. You can send the next one from <time>.`). In both
  messages a time reads `YYYY-MM-DD HH:MM UTC`.
- The admins are emailed at most once a day about the same plugin in the same organization. A
  second member's request within that day is recorded, but sends nothing, and the page tells them:
  **Your organization's admins were already told about this plugin today.**

Only installed, running plugins can be requested; a plugin the deployment does not have is a
question for a SuperAdmin. A plugin the organization has, a suspended one included, cannot be
requested (`409 plugin_already_granted`).

**Email must work.** Requests go out only through a real SMTP relay, set with `DJANGO_EMAIL_HOST`
and the other `DJANGO_EMAIL_*` settings, as for the market emails ([Sync](add-a-market-source.md#sync)).
Without one, the page says **Email isn't set up on this EpicStaff, so requests can't be sent; ask
your SuperAdmin.** instead of offering **Request**, and a request is refused with
`503 plugin_request_email_unavailable`. When every email of a request fails, the request is refused
with `502 plugin_request_not_delivered` and not recorded, so the member can try again at once.
EpicStaff's log records a request and its failures by user id and counts, never by email address.

**Who sees requests.** A person sees only their own last request for a plugin, on its Store page.
EpicStaff keeps no list of an organization's requests for admins to browse: the email is how they
learn of one. Requests are deleted with the organization.

## Activity and audit

Adding, removing and adding back a plugin from the Store are recorded as plugin activity, as a
SuperAdmin's grant, suspension and resume are: `grant_created`, `grant_suspended` (with the cause
`organization` for an admin of the organization, `grant` for a SuperAdmin) and `grant_resumed`. Their actor is the person who acted, shown by their email,
with "(SuperAdmin)" after it for a SuperAdmin ([Activity](../reference/service-account-api.md#activity)).
Org Admins read them in **Settings → Plugin activity**, and SuperAdmins on the plugin's
**Activity** tab. A request is not plugin activity. EpicStaff's audit log records each add, removal
and add back, saying it was made from the organization, and each request with its outcome and the
number of admins emailed, without addresses.

## A plugin no Store page shows

The buttons live on the plugin's Store page, on the listing of the source it is installed from.
A plugin installed from an upload, or from a source that was removed, has no such page: the
organization's admins cannot add it, remove it or add it back from the Store. A SuperAdmin does it
in the plugin's Grants table. The API still serves those admins for such a plugin.

## The API

The Store's buttons call these endpoints. Each needs a person signed in (a session; API keys
are refused with `403 permission_denied`) and `X-Organization-Id` naming the organization they act
in (`400 org_context_required` without it, `403 org_membership_required` for an organization the
caller is not a member of, `403 organization_deactivated` for a deactivated one the caller is a
member of). A SuperAdmin needs no membership, but gets `403 organization_deactivated` for a
deactivated organization and `404` for one that does not exist. A grant is never named by its id:
the endpoints act on the plugin's grant in that organization. None takes a body.

| Method and path | Who | Answer |
|---|---|---|
| `POST /api/plugins/<id>/organization/` | Edit on Organizations | `201` with the plugin's organization block. Refused with `403 permission_escalation_denied`, `404 plugin_not_found`, `409 plugin_not_running` or `plugin_already_granted` |
| `GET /api/plugins/<id>/organization/removal-preview/` | Edit on Organizations | `200` with the suspension preview; a list the caller cannot read has its total and an empty `items`, and `default_models` is empty without View on LLM configurations. `404 grant_not_found` when the organization does not have the plugin |
| `POST /api/plugins/<id>/organization/remove/` | Edit on Organizations | `200` with the block: `suspended`, cause `organization` (`grant` when a SuperAdmin removes it), the date the data is kept until. Refused with `404 grant_not_found`, `409 grant_not_suspendable` or `plugin_uninstalling` |
| `POST /api/plugins/<id>/organization/resume/` | Edit on Organizations | `200` with the block. Refused with `404 grant_not_found`, `403 permission_escalation_denied`, `409 grant_not_suspended`, `plugin_uninstalling` or `grant_suspended_by_superadmin` |
| `POST /api/plugins/<id>/organization/requests/` | A member without Edit on Organizations | `201` with the block, its `request` set; `notified` is `false` when the admins were already emailed that day. Refused with `404 plugin_not_found`, `409 plugin_not_running`, `plugin_already_granted`, `plugin_request_not_needed` or `plugin_request_no_recipient`, `429 plugin_request_too_soon`, `503 plugin_request_email_unavailable` or `502 plugin_request_not_delivered` |

On the first four, a caller without Edit on Organizations gets `403 permission_denied`; on
requests, a caller who has it, or a SuperAdmin, gets `409 plugin_request_not_needed`. The organization
block is also the `organization` field of the Store's plugin page, null without an organization
and on a listing of another source than the plugin's:

- `status`: `available`, `added`, `update_pending`, `revoked`, `suspended` or `unavailable`, the
  badges above;
- `actions`: what the caller may do now, among `add`, `remove`, `resume` and `request`;
- `add_blocked`: `{"code": "access_exceeds_role", "resource_types": [...]}` when the ceiling stops
  the caller, else null;
- `grant`: the grant's `state`, `suspension_cause` (`grant`, `uninstall`, `organization` or null),
  `suspended_at` and `purge_after`, or null;
- `pending_version`, the version the plugin is moving to, and `pending_reason`: `upgrading` (an
  upgrade, of the plugin or of this organization's step, is running), `upgrade_failed`,
  `installs_automatically` (the source offers it and its next sync installs it) or
  `awaiting_superadmin` (the source offers it and no SuperAdmin has taken it). The organization's
  own `upgrade_failed` wins over an open upgrade of the plugin. Both are null with nothing on its
  way, and while the grant is suspended or its data is being deleted;
- `revocation` (`reason`, `replacement_version`), or null;
- `installed_release`: the installed version, its user permissions with their built-in role
  defaults, its access, outbound hosts, database and review warnings;
- `request`: the caller's own last request (`requested_at`, `next_request_at`, `notified`), or
  null. `request` is left out of `actions` until `next_request_at`;
- `request_blocked`: `{"code": "email_unavailable"}` or `{"code": "no_recipient"}` when the caller
  could request the plugin but a request cannot be sent, else null.

Store rows and the Store's plugin page also carry `organization_status` (the same `status`, null
without an organization), `installed.market_source_name` (the source the plugin is installed from,
or null), and, for SuperAdmins only, `install_blocker`: `installed_from_other_source`,
`installed_from_removed_source`, `installed_from_upload`, `review_pending_from_other_source` or
`review_pending_from_upload`, with the `source` (`id`, `name`; null for an upload or a removed
source) and `source_url`, the source's address, kept after the source is removed (null for an
upload) ([The same plugin in two sources](add-a-market-source.md#the-same-plugin-in-two-sources)).

Every code is in [Error codes](../reference/error-codes.md).
