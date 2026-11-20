# Error codes

Every error EpicStaff's plugin API returns uses EpicStaff's error envelope:

```json
{ "status_code": 400, "code": "invalid_plugin", "message": "The plugin package is invalid. 2 problems found.",
  "errors": [ { "loc": "manifest.limits.memory_mb", "message": "asks for 2048; this EpicStaff allows at most 1024" } ] }
```

`code` is stable; `message` is for people and may change. `errors` is present on codes that list
problems; each `loc` is a dotted path with list indexes, prefixed by the part it refers to
(`package.`, `contents.`, `signature.`, `manifest.`, `market.`, `index.`, `revocations.`,
`plugins[…]`, `values.`, `overrides.`, `report.`), or the name of a login parameter or body
field. A submitted value is never echoed back.

## Plugin API codes

| Code | Status | When |
|---|---|---|
| `invalid_plugin` | 400 | The package breaks a format, layout or manifest rule, declares access this EpicStaff's permission catalog does not have, asks for more than the platform maximums, or holds nothing to install. `errors` lists each problem |
| `invalid_signature` | 400 | The package is signed, but the signature names another package or does not verify with the trusted key it claims |
| `package_too_large` | 413 | The upload is larger than `PLUGINS_MAX_PACKAGE_MB`; on an install from the Store, the version's `size` in the market's index is, and nothing is downloaded |
| `plugin_upgrade_unavailable` | 409 | The package cannot upgrade the installed plugin: it drops the backend or the database, or changes a migration file that is already applied. `errors` says which, with `loc` `manifest.backend`, `manifest.database` or `package.database/migrations/<name>`. See [compatibility and versioning](compatibility-and-versioning.md) |
| `plugin_version_not_newer` | 409 | Uploading, installing from the Store over an installed plugin (refused before the download) or approving a version that is not newer than the plugin's latest approved version (the version being installed by an open upgrade, else the installed one): the same version, an older one, or one that differs only in build metadata. The body also has `installed_version` and `latest_version`; `message` names both |
| `plugin_not_upgradable` | 409 | Approving a newer version while the plugin's state allows no upgrade: it is still provisioning, another upgrade is working, or a restore of its database runs |
| `review_outdated` | 409 | Approving an upgrade without `reviewed_against_package_id`, or naming another package than the version the new one is now compared with. Load the review again |
| `access_growth_not_acknowledged` | 400 | Approving an upgrade whose new version asks for new access without `access_growth_acknowledged: true` |
| `upgrade_not_cancellable` | 409 | Cancelling an upgrade that is not open, that adds a backend, whose database restore runs, or whose database already holds a migration of the new version (restore the backup first) |
| `upgrade_not_retryable` | 409 | Retrying an upgrade that has not failed, or with none open, or while a restore of its database runs |
| `plugin_upgrade_open` | 409 | Uninstalling a plugin while an upgrade is open (cancel it, or delete the plugin), or restarting a plugin stopped for its upgrade |
| `backup_not_found` | 404 | A backup that does not exist, is another plugin's, or whose file the plugin node no longer holds |
| `restore_not_allowed` | 409 | Restoring outside a failed migration or start of the open upgrade, while another restore runs, or a backup this upgrade did not take or whose file no longer matches its sha256 |
| `invalid_restore_phrase` | 400 | Restoring a backup with a `verification_phrase` that is missing or not exactly `restore-<plugin id>`. Checked after `backup_not_found` and `restore_not_allowed`, before anything changes |
| `upgrade_not_found` | 404 | A plugin node asks to advance an upgrade that does not exist or is another node's |
| `upgrade_not_current` | 409 | A plugin node asks to advance an upgrade that is over, has failed, or is not in the stage before the one asked for |
| `invalid_upgrade_advance` | 400 | A plugin node's request to advance an upgrade without the backup it needs, with a backup of another installation, upgrade, reason or version, with another backup than the one recorded, or with one whose sha256 is not the recorded one (`loc` `advance.backup.sha256`); also a body that does not follow the format. `loc` is under `advance`. Checked after `upgrade_not_found` and `upgrade_not_current` |
| `plugin_uninstalling` | 409 | Uploading a package for, approving a package of, or restarting a plugin that is uninstalled or being deleted; suspending, resuming, or retrying the install or upgrade hook of a grant of such a plugin; or changing the settings or limits of a plugin being deleted (they stay editable while it is uninstalled) |
| `plugin_package_not_found` | 404 | No such package; for a plugin node, a package that is neither the current package nor an open upgrade's target of one of its placements |
| `package_not_pending` | 409 | Approve or reject of a package that was already decided |
| `untrusted_not_acknowledged` | 400 | Approve of an untrusted package without `untrusted_acknowledged: true` |
| `market_listing_not_found` | 404 | An install from the Store of a plugin its source's listing no longer offers: the source does not list it, lists it with `listed: false`, or lists no stable version of it. Nothing is downloaded. Also the Store's page of a plugin a source does not list, or whose stored listing this EpicStaff can no longer read; the next sync fixes that |
| `market_listing_changed` | 409 | An install from the Store of a version that is not, or no longer, a stable version of the plugin in its source's listing, usually because a sync replaced the listing after the Store was loaded. Versions that differ only in build metadata are the same version. Nothing is downloaded; load the Store again |
| `market_package_mismatch` | 502 | An install from the Store downloaded a package that is not the one the source's index describes: more or fewer bytes than its `size` (by its `Content-Length`, while it streams, or at its end), another SHA-256 than its `sha256`, or a manifest whose `id` or `version` is not the listing's; the message names the field. Nothing is stored. See [the market protocol](market-protocol.md#downloading-a-package) |
| `market_package_untrusted` | 502 | An install from the Store downloaded a package that is not signed with a key pinned for its source: unsigned, or signed with another key, one in `PLUGINS_TRUSTED_SIGNING_KEYS` included. It is refused before review and nothing is stored. On approval, also a package whose source no longer pins the key that signed it. A signature with a pinned key that does not verify is `invalid_signature` |
| `plugin_identifier_taken` | 409 | An install from the Store of a plugin whose identifier is taken: the plugin is installed from an upload or from another market source, or a package of it waits for review that was uploaded or comes from another source. A plugin installed from the same source is updated instead ([Update a plugin from its source](../operator/add-a-market-source.md#update-a-plugin-from-its-source)). The message says which. A package from the same source waiting for review is replaced instead, as an upload replaces one. Checked before the download, again before the package is saved, and again when it is approved (an update must still come from the plugin's bound source) |
| `market_source_removed` | 409 | Approving a package installed from the Store whose source was removed after the download: the keys it was trusted through are gone. Reject the package |
| `market_release_revoked` | 409 | An install from the Store, or the approval of a package installed from it, of a version the source's last accepted `revocations.json` revokes (by version or with `"*"`). The message names the market and its reason. Nothing is downloaded; on approval the package stays waiting and can be rejected |
| `market_index_expired` | 409 | An install or update from the Store from a source whose last accepted `index.json` is past its `expires_at`: the source is stale. Its plugins stay listed. Nothing is downloaded; the next sync that accepts a fresh index lifts it, once the market has published one |
| `plugin_bound_to_market` | 409 | Uploading a package of a plugin installed from a market source: such a plugin is updated from that source only, signed with its keys. The message names the source. While the source exists, it says to update the plugin from its market source on the plugin's page; once the source was removed, that the plugin cannot be updated, and to delete it permanently and install it again |
| `plugin_not_found` | 404 | No plugin with this identifier, a deleted plugin included (its activity is still served); on the public endpoints and the login endpoints, a plugin that is neither running nor stopped for an upgrade; on the menu-icon endpoint (`GET /api/plugin-public/<id>/icons/<file name>/`), also a file the plugin's current package does not hold (an unknown file, or one only another package has); on the login endpoints (`plugin-authorize`, `login-organizations`), also a plugin without a backend, which nobody can log in to |
| `plugin_not_running` | 409 | A grant for a plugin that is not running (a plugin with a backend runs once its node reports it healthy); in plugin development mode, also setting development ports or downloading the development runtime file of a plugin that is not running |
| `plugin_already_granted` | 409 | The organization already has a grant for the plugin |
| `organization_inactive` | 409 | A grant to a deactivated organization |
| `package_file_mismatch` | 409 | The stored package file is missing or is not the file that was reviewed; reject it and upload again |
| `invalid_plugin_role_permissions` | 400 | A Roles-matrix write names a plugin that is not running and granted in the role's organization (or names it twice), or lists actions the plugin does not declare, repeats one, or gives any without `read`. `loc` is `plugins[<i>].plugin_identifier` or `plugins[<i>].actions` |
| `plugin_has_no_backend` | 409 | Settings, limits, runtime or restart of a plugin whose node package has no backend: the current package, or an upgrade's target once the plugin is stopped for it; also downloading the development runtime file of such a plugin, since there is no backend to develop |
| `plugin_development_mode_off` | 409 | Setting development ports or downloading the development runtime file while plugin development mode is off on this deployment (`PLUGINS_DEV_MODE=false`). Stopping development still works |
| `invalid_plugin_settings` | 400 | A settings write with an unknown key, a value of the wrong type or size, or clearing a required setting that has no default. `loc` is `values.<key>`. On an upgrade's approval, also a setting the new version needs that is still missing or invalid; `loc` is `settings.<key>` |
| `invalid_plugin_limits` | 400 | A limits write with an unknown limit, a value that is not a positive integer or would raise the limit, or a `cpu_priority` other than `low`. `loc` is `overrides.<key>` |
| `no_plugin_node` | 409 | Approving a package with a backend while no node named `PLUGINS_NODE_NAME` is registered: EpicStaff registers it at start-up (`manage.py seed_plugin_node`), so it has not started with plugins on since the node was configured, or `PLUGINS_NODE_NAME` changed |
| `plugin_node_full` | 409 | Approving a package with a backend while every port or Unix user id of the plugin node is taken |
| `no_plugin_database_server` | 409 | Approving a package with a `database` while no plugin database server is registered: EpicStaff registers it at start-up while plugins are on (`manage.py seed_plugin_node`), so EpicStaff has not been started with `PLUGINS_ENABLED=true` since the plugin database server was added |
| `node_not_authenticated` | 401 | A plugin node request without the node key, or with a wrong one |
| `placement_not_found` | 404 | A plugin node asks for the runtime credentials of a placement that is not its own |
| `invalid_node_report` | 400 | A plugin node report that does not follow the report format (fields this EpicStaff does not know are ignored). `loc` is under `report` |
| `signing_key_missing` | 503 | No plugin signing key exists yet, so no context can be signed; EpicStaff creates the first one at start-up with plugins on (`manage.py seed_plugin_node`) |
| `invalid` | 400 | A request body or query of the wrong shape, such as a missing `org_id`, a people lookup without 1 to 100 distinct positive user ids, or an unknown `action` filter on plugin activity. On the [token exchange](token-exchange.md), the body is not exactly `{"code", "code_verifier"}` with each value of its form, or is not JSON; `errors` lists each problem, `loc` being the field, an unknown key, or `body` |
| `invalid_authorize_request` | 400 | A [plugin login](token-exchange.md) authorize request with a missing, repeated or malformed parameter, or one the protocol does not name (such as `redirect_uri` or `return_path`). Answered as JSON, never as a redirect; `loc` is the parameter's name |
| `invalid_grant` | 400 | A token exchange whose code is unknown, expired (codes live 60 s) or already used, whose `code_verifier` does not match the code's challenge, that does not come from the plugin's own origin, or whose person changed their password after the code was issued. A failed exchange still uses up the code |
| `plugin_access_denied` | 403 | A token exchange for a person who lost access to the plugin in that organization after the code was issued, or for a plugin that stopped running since |
| `plugin_origin_refused` | 403 | A request from a plugin page (an `Origin` in the plugins base domain) to anything but the token exchange, `/api/plugin-public/*` included: plugin pages cannot call EpicStaff's API. The authorize navigation is not refused. Also a request with `Origin: null` to any `/api/auth/` endpoint or the password-change confirm, other than `GET`, `HEAD` and `OPTIONS`. See [what a plugin page cannot do](token-exchange.md#what-a-plugin-page-cannot-do) |
| `service_account_not_authenticated` | 401 | A plugin backend's `Authorization: PluginKey <key>` that EpicStaff does not accept: an unknown, revoked or replaced key (a replaced key works for 10 minutes after the next one is minted), a key whose organization is inactive or whose grant does not hold keys (only `granting`, `active` and `upgrading` do), or a request that did not come through the plugins network. Comes with `WWW-Authenticate: PluginKey` on the `/api/plugin-runtime/` endpoints. Read the key from the runtime file again and retry once; see the [service account API](service-account-api.md) |
| `invalid_on_behalf_of` | 400 | `X-EpicStaff-On-Behalf-Of` is not a user id: a decimal positive whole number below 2^63 |
| `on_behalf_of_not_allowed` | 403 | The person `X-EpicStaff-On-Behalf-Of` names may not use the plugin in the service account's organization: unknown, deactivated, no member, no `read` on the plugin, or the grant is not active (always while the install hook runs). One answer for every reason |
| `person_not_found` | 404 | The people endpoint: the user may not use the plugin in the service account's organization, members without `read` included |
| `grant_not_found` | 404 | Suspending, resuming, deleting the data of, or previewing a suspension or deletion of a grant, or retrying its install hook, when the grant does not exist or is another plugin's |
| `hook_not_retryable` | 409 | Retrying the hook of a grant whose install or upgrade hook has not failed |
| `grant_not_suspendable` | 409 | Suspending a grant that is already suspended, or in a state that cannot be suspended. Reload the grant: its `allowed_actions` lists what it allows |
| `grant_not_suspended` | 409 | Resuming a grant that is not suspended |
| `grant_not_purgeable` | 409 | Deleting the data of a grant whose data, or whose plugin, is already being deleted |
| `invalid_purge_phrase` | 400 | Deleting a grant's data or a plugin with a `verification_phrase` that is missing or not exactly the one the preview shows (`purge-<plugin id>-<organization name>`, `purge-<plugin id>`). A name changed since the preview changes the phrase: reload it. Checked after `…_not_found` and the conflicts, before anything changes |
| `plugin_not_uninstallable` | 409 | Uninstalling a plugin that is not provisioning, running or failed |
| `plugin_not_uninstalling` | 409 | Reinstalling a plugin that is not uninstalled |
| `plugin_not_purgeable` | 409 | Deleting a plugin that is uploaded (reject it instead) or already being deleted, or while a restore of its database runs |
| `removal_not_retryable` | 409 | Retrying the removal of a plugin whose plugin node has not reported the removal failed |
| `org_removed_hook_not_retryable` | 409 | Retrying a data removal (an organization removed hook) that is running, finished, or due already |
| `org_removed_hook_not_skippable` | 409 | Skipping a data removal that is running or finished |
| `plugin_suspended` | 409 | A flow run, test run, realtime conversation, voice call or code test-run would use something a plugin owns in the organization, and the plugin is not active there: suspended, still installing, its install failed, being upgraded, its upgrade failed, or its grant is gone. Every run of the organization's own flows that uses one of the plugin's resources is refused too. A secret the plugin owns counts as used when an `epicstaff_secret(<name>)` marker in an LLM or embedding configuration's `extra_headers` names it. The body also has `plugin` (`identifier`, `name`) and `organization` (`id`); it never names the resource. See [the plugin lifecycle](../explanation/lifecycle.md) |
| `hook_job_not_found` | 404 | A plugin node claims or reports a hook job that does not exist or belongs to another node; a SuperAdmin retries or skips a data removal that does not exist, is another plugin's, or is not a data removal |
| `hook_job_not_claimable` | 409 | A plugin node claims a hook job that is not waiting or not due yet, or that its kind's rules do not let run now: an install hook whose plugin is not running or whose grant is gone or has moved on; an upgrade hook whose plugin is not running or whose grant is not upgrading; an organization removed hook whose plugin is not running, uninstalled or being deleted, or whose grant is neither gone nor being deleted |
| `hook_job_not_running` | 409 | A plugin node reports the result of a hook job that is not running, or of another attempt than the running one |
| `invalid_hook_result` | 400 | A plugin node's hook result that does not follow the result format. `loc` is under `result` |

## Plugin market codes

What adding, previewing and syncing a [market source](../operator/add-a-market-source.md)
answers with, and downloading a package when a plugin is installed from the Store. Syncs run in
the background ([Sync](../operator/add-a-market-source.md#sync)): **Sync now** answers `202` with
the source and queues a sync, and a refused sync is shown as its `sync.status` `failing`, with the
same code (without the status) in `sync.error_code`, while the source keeps its last good listing.
A code only a sync records still has the status it would be answered with.

| Code | Status | When |
|---|---|---|
| `market_url_refused` | 400 | The address is not an `https://` URL, has a user name, password, query or fragment, or is longer than 2048 characters. Plain HTTP only in plugin development mode |
| `market_unreachable` | 502 | The market could not be read: the address resolves to a loopback, private, link-local or reserved address; the connection failed; the answer was not `200`; it was a redirect (the message names its target; EpicStaff follows none); it was compressed (a `Content-Encoding` other than `identity`); or a time limit passed: a step that did not answer in time, a file that took longer than 20 seconds, an operation that took longer than 45 seconds in all, or a package download that took longer than 240 seconds ([Fetching](market-protocol.md#fetching)) |
| `market_file_too_large` | 502 | A file is larger than its cap ([Layout](market-protocol.md#layout)), by its `Content-Length` or while it streams |
| `market_invalid` | 502 | A file is not a JSON object or breaks the [market protocol](market-protocol.md), or `index.json` or `revocations.json` names another market than `market.json`. On an install from the Store: the stored listing of that version no longer reads as valid (sync again; the entry is then left out). `errors` lists each problem, `loc` starting with the file's kind (`market.`, `index.`, `revocations.`) |
| `market_signature_invalid` | 502 | A signature is malformed, does not verify, its trusted comment does not name its file, or it was made with a key that is not pinned (on preview: a key `market.json` does not list); or `market.json` is signed with a key it does not list itself. A file signed with a key the source retired after a [key rotation](market-protocol.md#key-rotation): `<file> is signed with key <key id>, which this source retired on <YYYY-MM-DD HH:MM UTC>; the host is serving an outdated <file>. The last good listing is kept.`. When `market.json` is signed with a key the source never pinned, never had proposed and never retired, the message adds `If the market replaced its key and you never saw a 'New key' notice, ask its operator for the new fingerprint; you will have to remove and re-add the source.` ([A new key for a market](../operator/add-a-market-source.md#a-new-key-for-a-market)) |
| `market_protocol_unsupported` | 502 | A file is written for another version of the [market protocol](market-protocol.md#versioning) than this EpicStaff reads: its `protocol` is a whole number other than `1`, or the signed trusted comment of `market.json` names another protocol (`market protocol=2`). The message names the file and the protocol and says to update EpicStaff. A `protocol` that is missing or not a whole number is `market_invalid`, and a file whose signature does not verify stays `market_signature_invalid`. When adding a source, nothing is saved; a sync keeps the last good listing |
| `market_over_limit` | 502 | Checking the market's signed files went over a limit EpicStaff sets on it: 30 seconds of CPU time, 1 GiB of memory, or 60 seconds in all ([Limits](limits.md#market-sources)). EpicStaff checks them in a separate process and stops it at the limit. The message names the limit and the file, as in `Checking index.json used more than 30 seconds of CPU time, so EpicStaff stopped it.` When adding a source, nothing is saved; a sync keeps the last good listing |
| `market_sync_error` | 502 | Recorded by a sync that stopped on an unexpected error, a crash of the check's separate process included; the message gives a reference that EpicStaff's log records the error under. Also recorded for a sync that never finished (its container stopped, for example) once it has run for 15 minutes: `The last sync stopped before it finished`. The last good listing is kept, and the next scheduled sync tries again. Adding a source whose check crashes answers with it too, and saves nothing. Also: a check process that aborted (possibly out of memory), a source pinning more than 32 keys, and a host that refuses the check's resource limits (the check needs Linux; EpicStaff run directly on macOS can't check markets) |
| `market_access_denied` | 502 | The market's host answered `401` or `403`: the market is private and the request carried no read token, or the host refused the source's token. Also a source whose stored token EpicStaff can no longer decrypt (the secrets key changed). The message says which: `<url> answered HTTP 401: this market is private and needs a read token.`; `<url> answered HTTP 403: this market is private and needs a read token, or the host does not serve this file (some hosts answer 403 for a missing file).`; `<url> answered HTTP 401: the market refused EpicStaff's read token; replace it.` (`403` when the host answered that); or `EpicStaff can no longer decrypt this source's read token (the secrets key changed); enter it again.` On preview and add nothing is saved; a sync keeps the last good listing; an automatic update tries again at the next sync. Replace the token on the source ([Private markets](../operator/add-a-market-source.md#private-markets)) |
| `market_key_unconfirmed` | 502 | Recorded on a source by a sync only, never answered: `index.json` or `revocations.json` is signed with a key the market proposed and no SuperAdmin has confirmed, or `market.json` is signed with such a key (the market finished its key rotation before the key was confirmed). The message names the file, the key id and fingerprint, as in `index.json is signed with key <key id> (SHA256:…), the new key the market proposed, which no Superadmin has confirmed.` The last good listing is kept; confirm the key if its operator gave you that fingerprint ([A new key for a market](../operator/add-a-market-source.md#a-new-key-for-a-market)) |
| `market_key_changed` | 409 | Adding a source whose `market.json` is no longer signed with the key the preview showed: nothing is saved; preview again. Confirming a market's new key that the source no longer proposes (the market withdrew it, or another SuperAdmin confirmed it first): `The market does not propose key <key id> any more; reload the page and compare the fingerprint again.` Or one that would take the source past 32 pinned keys: `Key <key id> was not confirmed: this source already pins 32 keys, the most EpicStaff checks a market with. Remove the source and add it again.` Nothing changes |
| `market_rolled_back` | 502 | A sync read an `index.json` or `revocations.json` whose `sequence` is lower than the last one accepted, or a `revocations.json` whose `sequence` is lower than the `revocations_sequence` of the `index.json` read with it (also when a source is added, and then nothing is saved): an old copy served again, which can mean the market's host was tampered with or the market's files were copied in the wrong order. The message names the file and both sequences. The last good listing is kept. Never remove and re-add the source to clear it ([Expiry and replay](market-protocol.md#expiry-and-replay)) |
| `market_source_exists` | 409 | Adding an address that is already a source (compared after normalizing: lower-case host, trailing `/`) |
| `market_source_not_found` | 404 | No source with this id; on an install from the Store, also a source removed while its package downloaded, in which case nothing is stored |

## Gateway codes

What a client of a plugin's own address (`https://<id>.<plugins base domain>/api/**`) gets when
the gateway refuses its request. The request never reaches the plugin.

| Code | Status | When |
|---|---|---|
| `login_required` | 401 | The path is not one of the plugin's [public paths](../how-to/public-paths.md), and the request carries no acceptable plugin login token: none, a malformed, expired or another plugin's token, or one whose person is deactivated or changed their password; also, for a person still a member of the organization, one whose grant was suspended or re-created. Comes with `WWW-Authenticate: Bearer`. The JS SDK renews the token once and retries |
| `not_found` | 404 | No running plugin with a backend has this address, or the path is not canonical (dot segments, encoded dots, doubled slashes, a path into the platform's own `/_epicstaff/` paths) |
| `rate_limited` | 429 | The client went over the public path's `rate_limit_per_minute`. Comes with `Retry-After: 60` |
| `request_too_large` | 413 | The body is larger than the public path's `max_body_kb`, or its size is not declared (a chunked body, or a `POST`, `PUT`, `PATCH` or `DELETE` without `Content-Length`) |
| `plugin_unavailable` | 503 | The plugin is installed but its process is not running and healthy right now, or EpicStaff cannot sign a context yet; for a member of an organization whose upgrade failed, every path that is not public. Comes with `Retry-After: 30` |
| `plugin_maintenance` | 503 | The plugin is stopped for an upgrade: every path, public ones included. Also, once the plugin is back, a path that is not public for a member of an organization whose upgrade hook has not finished. Comes with `Retry-After: 30` and `X-EpicStaff-Gateway-Deny: maintenance`; the JS SDK reports `availability: maintenance` |
| `forbidden` | 403 | The token is valid, but its person may no longer use the plugin in its organization: their membership was removed, their role lost View, or the organization was deactivated. Someone no longer a member, or of a deactivated organization, gets this before any answer about the organization's grant, so they learn nothing of its suspension or upgrade. The JS SDK reports no access and does not retry |

A request that reaches the plugin process without a valid gateway context, which only happens
when something on the plugin node calls the process directly, is answered by the Python SDK with
`401 {"code": "context_invalid"}`; see the [gateway context](gateway-context.md).

## Codes from EpicStaff's API

The plugin endpoints also return EpicStaff's general codes:

| Code | Status | When |
|---|---|---|
| `not_authenticated` | 401 | No login, or an expired one |
| `permission_denied` | 403 | The caller may not use the endpoint: plugin administration by anyone but a SuperAdmin, any write with an API key, a Roles-matrix write without the right to edit roles in the organization, plugin activity without the Audit View permission, a service-account call that the plugin's declared `access` does not cover, or a service-account call to an endpoint that only people use ("Plugin service accounts cannot use this endpoint.") |
| `unsupported_media_type` | 415 | A package upload that is not `multipart/form-data`, or a token exchange that is not `application/json` |
| `throttled` | 429 | More than 120 token exchanges a minute from one client address, or a service account over its `requests_per_minute` ([Limits](limits.md)). Comes with `Retry-After` |
| `not_found` | 404 | A plugin activity event of another organization, or one that does not exist |
| `org_context_required` | 400 | The available-plugins list without `X-Organization-Id` |
| `org_membership_required` | 403 | The available-plugins list for an organization the caller is not a member of |
| `organization_not_found` | 404 | An organization that does not exist, or whose roles the caller may not read; for a service account, any organization but its own in `X-Organization-Id` |
| `role_not_found` | 404 | A role that does not exist, or a custom role of an organization whose roles the caller may not read |
| `built_in_role_immutable` | 403 | A Roles-matrix write on a built-in role: built-in roles always have the manifest defaults |
| `permission_escalation_denied` | 403 | A Roles-matrix write adding or removing an action the caller does not hold on that plugin themselves, or giving someone a role with such an action |
| `secret_marker_not_referenceable` | 409 | A run a plugin starts, or `process-rag-indexing/` called with a plugin's key, when an LLM or embedding configuration's `extra_headers` names, through `epicstaff_secret(<name>)`, a secret the plugin did not create. That includes a name no secret has, and a name shared with someone else's binned secret. A person's run of the same flow is not refused. The message reads "This credential can reference only secrets it created, but a model configuration used here names another secret in a header, so this cannot start." |

## Login callback errors

What the authorize step puts in the callback page's fragment (`#error=<code>&state=<state>`)
instead of a code. They are OAuth's words, not API codes; the JS SDK turns them into its login
states. See [token exchange](token-exchange.md).

| Code | When |
|---|---|
| `login_required` | No EpicStaff session, on a silent request (`prompt=none`). Without `prompt` the browser goes to EpicStaff's login page instead |
| `access_denied` | The person may use the plugin in no organization, or not in the one named by `org` |
| `interaction_required` | The person may use the plugin in several organizations and none was named, on a silent request. Without `prompt` the browser goes to EpicStaff's organization chooser instead |
| `temporarily_unavailable` | The person may use the plugin once an upgrade finishes: the plugin is stopped for its upgrade, or their organization's upgrade has not finished. The JS SDK reports `availability: maintenance` |
