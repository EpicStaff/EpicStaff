# Add a market source

A market source is a [market](../reference/market-protocol.md) a deployment pulls its plugin
listing from. Adding one pins the market's signing key: from then on, EpicStaff accepts the
market's files only when that key signed them. This page is for SuperAdmins; the plugin platform
must be on ([Enable the plugin platform](enable-plugins.md)).

Market sources are deployment-wide, like installed plugins: every SuperAdmin sees the same ones,
and organizations do not have their own. Only SuperAdmins see or change them, and only signed in
to EpicStaff: API keys are refused, a SuperAdmin's included. Everyone in an organization can
browse what the sources list ([Browse the Store](#browse-the-store)); only a SuperAdmin installs.
An installed plugin is then added to organizations by a SuperAdmin, or by their own admins from
the Store ([Add plugins to an organization](organization-plugins.md)).

## Before you add a market

Get three things from the market's operator, through a channel you already trust (their website
over HTTPS, a signed e-mail, in person):

- the market's address, an `https://` URL;
- its signing key's **key id**, 16 hexadecimal digits such as `41B1052724E3F245`;
- the key's **fingerprint**, such as `SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0`;
- for a private market, the **read token** it issued to your deployment ([Private
  markets](#private-markets)).

The fingerprint is what proves the key: the key id is chosen at random, so anyone can make a key
with the same id, but not one with the same fingerprint. A market operator gets both from
`epicstaff-store keygen` or `epicstaff-store market check`.

## Add it

1. Open **Plugin market** in EpicStaff's administration, then **Sources**, and choose **Add
   source**.
2. Enter the market's address and choose **Check market**. EpicStaff reads its `market.json` and
   shows the market's name, description, homepage and contact, and the key that signed it, with
   its key id and fingerprint. Nothing is saved yet.
3. Compare the key id and the fingerprint with what the market's operator gave you, character by
   character. If they differ, cancel: someone else may answer at that address.
4. Choose **Add source**. EpicStaff reads the market again, pins the key you saw, and saves the
   source. If the market is signed by another key by then, it refuses (`market_key_changed`) and
   saves nothing; start again and compare again. It also reads the market's index and revocation
   list, checks them with that key and within the [check limits](#check-limits), and remembers
   how recent they are: every later sync must be at least as recent. If either is refused,
   nothing is saved.

The new source's first sync is queued at once, and loads its listing in the background
([Sync](#sync)). The [Store](#browse-the-store) lists the plugins of every source.

If the market is [rotating its key](#a-new-key-for-a-market), **Check market** says that it is
replacing the key you compare with a new one, and shows the new key's id and fingerprint.
EpicStaff pins the key that signed `market.json`, the one you compared, and right after adding
shows the new key for you to confirm.

### Private markets

A private market answers only deployments that hold a read token it issued; its `market.json`
says `"access": "token"`. The **Access** column of the sources list marks such a source
**Private**.

**Enter the token when you add the source.** When **Check market** gets `401` or `403` from the
market, it fails with `market_access_denied` (`<url> answered HTTP 401: this market is private
and needs a read token.`) and the dialog shows a password field for the token; enter it and check
again. A `403` gets `<url> answered HTTP 403: this market is private and needs a read token, or
the host does not serve this file (some hosts answer 403 for a missing file).`: if a token does
not help, check the address with the market's operator. **Check market** sends the token but does not keep it; **Add source** stores it. A token is
16 to 1024 characters: letters, digits and `- . _ ~ + /`, optionally ending in `=`. Anything else
is refused with that rule as the message, never with the value you typed.

**How it is kept.** EpicStaff encrypts the token with `SECRETS_ENCRYPTION_KEY`, as it does
plugin settings, and never shows it again: the source shows `Read token set · ends with …x9Qa ·
<date>` (its last 4 characters and when it was set), or `No read token`. The token is never
written to a log or an audit line; the audit records only that it was set, replaced or removed.
It is sent only as `Authorization: Bearer <token>` to addresses under the source's own address
(the market's files, its packages and its images), never through a redirect. EpicStaff refuses
to send it to an address that would leave the source's own once `..` segments are resolved, or
that has a `%` after it.

**Add, replace or remove it** on the source with **Add token**, **Replace token** or **Remove
token**; each queues a sync at once (while a sync runs, one more runs once it ends, unlike **Sync now**). A market that refuses the token, because its operator revoked
it, makes the sync fail with `market_access_denied` (`<url> answered HTTP 401: the market refused
EpicStaff's read token; replace it.`). The source keeps its last good listing, its failing row
offers the token action next to the reason, nothing installs from it until you enter a new token,
and automatic updates try again after the next sync.

If the deployment's secrets key changes and the key the token was encrypted with is dropped from
`SECRETS_ENCRYPTION_PREVIOUS_KEYS`, EpicStaff can no longer read the token: the sync fails with
`market_access_denied` (`EpicStaff can no longer decrypt this source's read token (the secrets key
changed); enter it again.`). Enter it again with **Replace token**.

In [plugin development mode](../how-to/local-development.md), a market served over plain
`http://` receives the token in clear; use a token issued for development there.

### A market on your internal network

A company can run its market inside its own network, at an address such as
`https://market.internal.example:8443/` that resolves to `192.168.110.80`. EpicStaff refuses such
an address for an ordinary source. Two people allow it, each for their part:

1. **The server administrator** turns it on for the deployment in `src/.env`, names the networks
   the markets are on, and recreates django_app and django_jobs, which read them ([4.
   Apply](enable-plugins.md#4-apply)). The list is required: there is no "any private
   address" setting. Name as little as you can, ideally the markets' own addresses:

   ```
   PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED=true
   PLUGINS_MARKET_INTERNAL_NETWORKS=192.168.110.80/32
   ```

2. **A SuperAdmin** marks the source as on the internal network when adding it (and when
   checking it first), or later on the source. If the market's certificate comes from the
   company's own certificate authority, they paste that CA's certificates (PEM) on the source too.

What a source on the internal network may reach:

- Only addresses inside the networks of `PLUGINS_MARKET_INTERNAL_NETWORKS`, and of those only
  private (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), shared (`100.64.0.0/10`),
  unique-local (`fc00::/7`) or public ones.
- Never, for any source: the networks of Django's own container (the subnets of its network
  interfaces, where `redis`, `crewdb`, `storage` and EpicStaff's other services are, and their
  gateways, which are the Docker host), read again at every fetch; loopback; link-local
  (`169.254.0.0/16`, the cloud metadata address `169.254.169.254`, `fe80::/10`); multicast,
  reserved and unspecified addresses. A refusal for the container's own network does not name the
  address, so it cannot be used to map that network.
- Every address the host resolves to must pass: a name that also resolves to a refused address is
  refused whole.
- Any port: the rule looks at addresses, so `:8443` in the address is fine.

A market on the Docker host itself is reached at the host's own LAN address (`192.168.110.80`
above), not through the Docker bridge's gateway, which is refused.

Its certificate: the public roots EpicStaff trusts for every market, plus the source's own CA
certificates, for this source's connections only. The certificate must still name the market's
host, and HTTPS, the refusal of redirects and of proxies stay as for every source. Up to 10 CA
certificates (64 KiB in all) are accepted, each a CA (`basicConstraints CA:TRUE`) that is valid
now; a private key or any other text is refused, so paste the CA certificates only, never the
market's key. The source shows each certificate's SHA-256 fingerprint, subject and expiry, never
the PEM.

What you see when it is not allowed:

- Adding, checking or marking a source while `PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED` is off
  answers `market_internal_network_disabled`: *Markets on the internal network are turned off on
  this server*.
- If the server administrator turns it off later, the marked sources are kept, but their syncs,
  installs and updates fail with the same code and message until it is on again or a SuperAdmin
  clears the mark. Clearing the mark always works, and removes the source's CA certificates.
- CA certificates for a source that is not marked answer `market_internal_ca_refused`, and
  certificates that are not accepted `market_internal_ca_invalid`; both say why under
  `internal_ca_certificates`.
- A source not marked whose address resolves to an internal address fails with
  `market_unreachable`; the message says to mark the source, or, with the switch off, that the
  server administrator must enable it.

Who set or cleared the mark, and each CA certificate added or removed (by fingerprint), is in the
audit log (`plugins.market.internal_network_changed`, `plugins.market.internal_ca_changed`), with
the source's address; a preview logs whether it asked for the internal network and how many CA
certificates it trusted.

**Why it takes both.** A SuperAdmin types a market's address. Without the public-address rule
that address could make EpicStaff connect to any service on its own network, a database, an
admin console, or the cloud metadata service that hands out credentials, and report what
answered. The switch keeps that decision with whoever runs the server, and the required list of
networks narrows it to where the markets really are. Django's own container networks are refused
whatever the list says, because EpicStaff's own services and the Docker host sit at private
addresses too: without that rule, a marked source named `redis` would reach EpicStaff's Redis.
Loopback and link-local stay refused as well, so a DNS record that is changed or spoofed cannot
point EpicStaff at itself or at the metadata service. A CA can sign a certificate for any name,
so a company CA trusted for every connection could vouch for a public market too, and serve a
market of its own under that market's name; kept on the one source it was given for, it vouches
for nothing else. The signatures on the market's files are checked whatever CA signed the
certificate: the certificate protects the connection and the read token, never what is trusted
in a package.

## Sync

A sync reads the market's three files again. It replaces the source's listing only when every
file verifies with the pinned key and follows the [market
protocol](../reference/market-protocol.md#what-epicstaff-checks); otherwise the source keeps its
last good listing and shows why the sync failed.

**Syncs run in the background, on a schedule.** Each source is synced again
`PLUGINS_MARKET_SYNC_INTERVAL_MINUTES` after its last sync ended, whether it succeeded or failed:
every 60 minutes by default. The setting is a whole number from 5 to 1440 (one day), the same for
every source, set in `src/.env` ([Enable the plugin platform](enable-plugins.md#3-settings));
with plugins on, EpicStaff refuses to start with another value. EpicStaff's `manager` service
looks for sources that are due every 5 minutes, so a sync can start up to 5 minutes after its
time. A source you add is synced at once.

**Sync now** queues a sync of the source right away and returns at once; the sync itself runs in
the background, and the page follows it and shows its outcome when it ends. While a sync of the
source is waiting or running, **Sync now** is disabled, and asking through the API queues no
second one. Only one sync of a source runs at a time, and sources sync independently: a market
that fails, or is slow, never holds up the others. Confirming a market's new key, adding, replacing or removing a read token, changing the
internal-network mark or its CA certificates, and turning on [beta versions](#beta-versions) are the
exceptions: while a sync runs, each queues one more for when it ends, so the change is used
without waiting for the schedule.

| Status | Meaning |
|---|---|
| Never synced | Added, not synced yet |
| OK | The last sync replaced the listing |
| Failing | The last sync was refused; the reason and its [code](../reference/error-codes.md#plugin-market-codes) are shown. The listing is the last good one |

Next to the status, the page shows what the source is doing:

| Shown | Meaning |
|---|---|
| Waiting to sync | A sync is queued and starts as soon as EpicStaff's sync worker is free |
| Syncing… | A sync is running |
| Next sync in *n* min | Nothing is running; the next scheduled sync is due then |
| Scheduled sync overdue | The next scheduled sync is more than 15 minutes late. Scheduled syncs are started by the `manager` service and run in `django_jobs`, so one of them is most likely not running: check `docker compose ps`. **Sync now** still works without `manager` |
| Stale | The listing's index is past its `expires_at`: nothing installs from the source until a sync accepts a fresh index ([Old, expired and revoked listings](#old-expired-and-revoked-listings)) |

A sync that never finishes, because its container stopped for example, is recorded as failing
with `market_sync_error` (`The last sync stopped before it finished`) 15 minutes after it
started, and the source is synced again on schedule.

Common reasons for a failing sync:

- `market_signature_invalid`: a file changed after it was signed, or was signed with a key you
  have not pinned. A file signed with a key the source retired after a rotation (`… which this
  source retired on <date>; the host is serving an outdated <file>.`) means the host serves an old
  copy: tell the market's operator. Only when the key is one the source never pinned, never had
  proposed and never retired does the message add that you will have to remove the source and add
  it again ([A new key for a market](#a-new-key-for-a-market)).
- `market_key_unconfirmed`: the market now signs with a key it announced and you have not
  confirmed. Use **Confirm new key…** once you have compared its fingerprint ([A new key for a
  market](#a-new-key-for-a-market)).
- `market_access_denied`: the market is private and refused the request: the source has no read
  token, the market refused it, or EpicStaff can no longer decrypt it. Use the token action next to
  the reason ([Private markets](#private-markets)).
- `market_unreachable`: the market did not answer in time, answered with an error, redirected,
  or answered compressed. A redirect is shown with its target; if the market moved, remove the
  source and add the new address. A compressed answer means the market's server compresses files
  on the fly; its operator has to serve them as they are.
- `market_invalid`: a file breaks the protocol; the problems are listed. Tell the market's operator.
- `market_protocol_unsupported`: the market now publishes a newer version of the market protocol
  than this version of EpicStaff reads. Update EpicStaff.
- `market_over_limit`: checking the market's files went over a [check limit](#check-limits). Tell
  the market's operator; a real market's files take a fraction of the limits.
- `market_sync_error`: the sync stopped on an unexpected error. The message gives a reference to
  look up in EpicStaff's log; the next scheduled sync tries again.

A sync that succeeds can still report **entries skipped**: plugins or versions in the market's
index that this version of EpicStaff cannot read, usually because they were made for a newer
EpicStaff (a newer hook API, or access declared in a form this version does not know). EpicStaff
leaves each one out rather than show part of what the plugin asks for, so the store lists the
plugin's other versions, or not the plugin at all when none is left; the problems of each skipped
entry are listed. The rest of the listing is up to date, and nothing is wrong with the market:
upgrading EpicStaff makes those entries readable. Revocations are never skipped: one this version
cannot read fails the whole sync. So does an index with more than 1000 entries this version
cannot read: the sync fails with `market_invalid`, the source keeps its last good listing, and the
first entry left out shows why. Most often the market now targets a newer EpicStaff; upgrading
fixes it ([Versioning](../reference/market-protocol.md#versioning)).

### Check limits

EpicStaff checks a market's three signed JSON files in a separate process before it reads them
itself, on every sync and when you add a source. That process has none of EpicStaff's
credentials, and hard limits: **30 seconds of CPU time, 1 GiB of memory, and 60 seconds in all**.
A real market's files take a fraction of that. Files that take more, even validly signed ones,
are refused with `market_over_limit`, naming the limit and the file: a sync keeps the last good
listing, and adding the source saves nothing. Downloading the files has limits of its own ([What
EpicStaff fetches, and from where](#what-epicstaff-fetches-and-from-where)). See also
[Limits](../reference/limits.md#market-sources).

### Old, expired and revoked listings

- A sync refuses an index or revocation list older than the one it already accepted (a lower
  `sequence`), or a revocation list older than the one the index names: the source shows
  *failing* with `market_rolled_back` and keeps its last good listing. An old copy served again
  can mean the market's host was tampered with, or that the market's operator copied its files
  in the wrong order; ask the market's operator.
- Never remove a source and add it again to clear `market_rolled_back`. Adding a source accepts
  whatever its host serves at that moment as the starting point, so re-adding it throws the
  rollback protection away and can bring back a version the market revoked ([Accepted
  risks](../explanation/accepted-risks.md#a-markets-first-listing-is-taken-as-served)). Wait
  for the market's operator to publish again.
- A version the market revoked can't be installed from the Store, and a package of it waiting for
  review can't be approved.
- Past the index's expiry (`expires_at`) the source is **Stale**. Its plugins stay listed, and
  their Store pages say the listing expired on that date, but nothing installs or updates from
  the source (`market_index_expired`) until a sync accepts a fresh index. Scheduled syncs go on,
  so the source recovers by itself once the market publishes again.
- When a source becomes stale, EpicStaff emails every active SuperAdmin who has an email
  address, each in a message of their own: the source's name and address, when its index
  expired, its last good sync and its last error code, with a link to **Sources**. It sends this
  once for each expiry; a fresh index that expires in turn sends a new one. Nothing is sent when
  the source recovers.
- The email goes out only through a real SMTP relay, set with `DJANGO_EMAIL_HOST` and the other
  `DJANGO_EMAIL_*` settings. Without one, EpicStaff sends nothing, since its fallback would write
  every SuperAdmin's address to its log, and logs a warning, without addresses, at each sync of a
  stale source. The email is sent at the first sync after a relay is set, if the source is still
  stale.

### A revoked version you run

When the source a plugin is bound to revokes the version it runs, EpicStaff warns you after the
sync that brings the revocation. It never stops the plugin: it keeps running in every
organization, with its access, until you act. Only the bound source counts: a plugin installed
from an upload, or from another source, is not warned about.

The plugins list marks the plugin **Revoked by** the market, with the market's reason. The
plugin's page shows a warning with the reason, when the market revoked the version, and the
replacement it recommends, with these actions:

- **Review update to** a version, when the source offers a newer version it has not revoked: the
  usual update review ([Update a plugin from its source](#update-a-plugin-from-its-source)).
- **Suspend in organizations** brings the organizations the plugin is added to into view, to
  suspend it where it should stop.
- **Uninstall…**, when the plugin may be uninstalled.

When the replacement is older than the installed version, the warning says so: EpicStaff never
installs an older version over a newer one. When the source was removed, the warning stays and
says the plugin cannot be updated. The warning goes away once the plugin runs another version,
or when a sync accepts a revocation list that no longer revokes it. EpicStaff never suspends a
revoked plugin by itself ([Accepted
risks](../explanation/accepted-risks.md#revocations-are-advisory)).

EpicStaff also emails every active SuperAdmin who has an email address, each in a message of
their own. All the revocations one sync of a source finds go in one email, naming each plugin,
its installed version, the reason, when it was revoked and the replacement, with a link to the
plugin's page. Each revocation is emailed once. As for the stale email, it goes out only through
a real SMTP relay (`DJANGO_EMAIL_HOST`); without one EpicStaff sends nothing and logs a warning,
and the next sync the source accepts after a relay is set sends it. See [What EpicStaff does with
revocations](../reference/market-protocol.md#what-epicstaff-does-with-revocations).

## A new key for a market

A market replaces its signing key in two steps ([Rotate the market's
key](../how-to/publish-a-market.md#rotate-the-markets-key)). First it announces the new key in a
`market.json` signed with the key you pinned, and goes on signing everything with that key. Its
trusted key is then marked **Retiring** on the source. At the next sync EpicStaff records the new
key as proposed, and:

- the Sources page shows a banner for each proposed key, with its key id, fingerprint and the key
  that endorsed it, and **Confirm new key…**;
- every active SuperAdmin with an email address gets one email per sync that finds new proposals,
  `EpicStaff: the plugin market <name> proposes a new signing key` (or `proposes <n> new signing
  keys`). It names the market and its address, each key's id, fingerprint and endorsing key id,
  and links to the Sources page. It goes out only through an SMTP relay (`DJANGO_EMAIL_HOST`).
  Each proposed key is emailed once: a key the market stops proposing and proposes again is not
  emailed again.

**Confirm it only if the market's operator gave you that exact fingerprint through a channel
other than the market**, as for the first key ([Before you add a market](#before-you-add-a-market)).
Anyone holding the market's current key can announce a key of their own; the announcement proves
only that. **Confirm new key…** shows the full public key and its fingerprint; compare them, then
confirm (Enter does not confirm). Confirming pins the new key next to the old one and queues a
sync (while a sync runs, one more runs once it ends, unlike **Sync now**). It is refused with `market_key_changed`, and nothing changes, when:

- the market no longer proposes the key, or another SuperAdmin confirmed it first: `The market
  does not propose key <key id> any more; reload the page and compare the fingerprint again.`
- the source already pins 32 keys: `Key <key id> was not confirmed: this source already pins 32
  keys, the most EpicStaff checks a market with. Remove the source and add it again.`

A proposed key is never trusted until you confirm it: no file and no package it signs is accepted
from this market. Nothing changes while the market keeps signing with its current key. Once the
market finishes the rotation and signs with the new key, a source that has not confirmed it fails
to sync and keeps its last good listing; its failing row offers **Confirm new key…** next to the
reason:

> `index.json is signed with key <key id> (SHA256:…), the new key the market proposed, which no
> Superadmin has confirmed. Confirm it on the Sources page only if the market's operator gave you
> this fingerprint through another channel. The last good listing is kept.`

A proposal the market stops listing is withdrawn from the source, but only by a sync that accepts
all the market's files. On a source that confirmed the new key, the first sync that accepts the
market signed with it retires the old key: EpicStaff keeps it, marked retired and no longer shown,
and never trusts it for this market again. A file the old key signs is then refused as an
outdated copy: `<file> is signed with key <key id>, which this source retired on <YYYY-MM-DD
HH:MM UTC>; the host is serving an outdated <file>. The last good listing is kept.` If the
market lists a retired key again, it is a new proposal, emailed and confirmed like any other.
There is no action to decline a key: if you do not trust it, leave it unconfirmed, and remove the
source once the market has finished the rotation.

After a rotation, the first update of each plugin from the market is signed with another key than
the installed version. The plugin's page says that its signer changed, and the update waits for a
SuperAdmin's review even on a source that [updates automatically](#update-policy).

**A market that lost its key** cannot announce a new one: nothing can endorse it. Its operator
publishes the market again with a new key and tells you through their own channel; the source then
fails with `market_signature_invalid`, whose message adds: `If the market replaced its key and you
never saw a 'New key' notice, ask its operator for the new fingerprint; you will have to remove and
re-add the source.` (shown only for a key the source never pinned, never had proposed and never
retired). Remove the source and add it again, comparing the new fingerprint. That resets
the source's replay baseline ([Accepted
risks](../explanation/accepted-risks.md#a-lost-market-key-means-adding-the-source-again)), and the
plugins installed from the old source stay installed but can no longer be updated from the market
([The source a plugin is bound to](#the-source-a-plugin-is-bound-to)): to update one, delete it
permanently and install it again from the new source.

## Browse the Store

The **Plugin store** lists the plugins of every source. Members find it through **Browse
plugins** in the Apps list; SuperAdmins also from **Plugin market**, next to **Sources**.

**Who may browse.** Everyone signed in to EpicStaff who belongs to an organization: Viewers,
Members and Org Admins, and SuperAdmins, also outside any organization. The catalogue is the same
for everyone. What depends on who looks is the plugin's status in the organization they are
working in (**Available**, **Added**, **Update pending**, **Revoked by market**, **Suspended**),
and what they may do about it: an Org Admin adds and removes plugins there, a Member or Viewer
requests one from the admins ([Add plugins to an organization](organization-plugins.md)). Nobody
sees another organization's plugins. API keys, a SuperAdmin's included, and plugins' own
credentials are refused: the Store is a page for people. Only a SuperAdmin sees **Install**, and
why a plugin cannot be installed from a listing.

**What it shows.** Search by name, summary, plugin id or publisher; filter by source, category,
**Installed** (installed on this deployment from that source) and **In my organization** (in the
Apps list of the organization you are working in). A plugin installed from an upload is not shown as
installed in the Store, since it did not come from a source. Each plugin has a page with its
description, screenshots, what it asks for in plain words (permissions, access to EpicStaff,
outbound hosts, a database of its own), the review warnings, the market's checks and review, the
commit it was built from, its versions with their changelogs (revoked and deprecated versions marked),
what data it sends where, and its links. Beta versions are shown only for a source that [offers
them](#beta-versions). Market text is shown with
the rules in [What the Store shows](../reference/market-protocol.md#what-the-store-shows): no raw
HTML, no images inside the text, links only to `https://` and `mailto:` addresses, opening in a
new tab.

**Images.** Icons and screenshots are downloaded after each sync and served from EpicStaff
itself, never loaded from the market by someone browsing. EpicStaff keeps an image only when it
is the exact size and SHA-256 the signed index lists and follows the [image
rules](../reference/market-protocol.md#images): an icon is a PNG or an inert SVG of at most
64 KiB; a screenshot a PNG, JPEG or WebP of at most 1 MiB, at most 10 per plugin. A sync spends at
most 120 seconds on images, 128 MiB and 500 files, each file at most 20 seconds, and EpicStaff
stores at most 256 MiB of images per source; the next sync downloads the rest. An image that fails is skipped and logged as a warning,
never fails the sync, and is retried at most once a day; until then the Store shows a placeholder
icon or leaves the screenshot out. An image the market describes in a way this version of
EpicStaff does not know, a newer format for example, is left out the same way, and the plugin is
still listed. A stored image is reachable without signing in by its address,
which contains its SHA-256 ([Accepted
risks](../explanation/accepted-risks.md#store-images-are-reachable-by-their-hash)).

**When a market is down.** Browsing reads only what EpicStaff stored at the last good sync, so
the Store, the plugin pages and the images keep working while a market cannot be reached.
Installing needs the market, since the package is downloaded then.

### Beta versions

A source offers only its stable versions until a SuperAdmin turns on **Offer beta versions** for
it, in the **Updates** column of **Sources**, and confirms (through the API, `PATCH
/api/admin/plugin-market-sources/<id>/` with `{"include_beta": true}`). The Store then also shows
the versions the market publishes on its `beta` channel, marked **Beta**, and a SuperAdmin may
install one, or update a plugin to one. Turning it on queues a sync. [Automatic
updates](#update-policy) never install a beta version.

Turning it off takes the beta versions out of the Store at once. An installed one keeps running,
and a later stable version is offered as its update.

### Deprecated versions and unlisted plugins

A market can deprecate a version, with a message for its users. The Store marks it, and
**Install** takes it only when every other version is revoked or deprecated too; it is never
offered as an update. While an installed plugin runs a deprecated version, the plugins list and the
plugin's page say so with the market's message. This is advice only: the plugin keeps running, and
no email is sent.

A plugin its market unlists (`"listed": false`) leaves the Store and cannot be installed any
more. One already installed from the source still gets its updates, and its page says that the
market no longer lists it.

## Install a plugin from the Store

A SuperAdmin sees, for each plugin in the Store, whether it is installed, and otherwise an
**Install** button for its newest version that is neither revoked nor deprecated (a stable one,
unless the source offers [beta versions](#beta-versions)). When the plugin's id is taken by a plugin or a
package from elsewhere, **Install** is disabled and says why ([The same plugin in two
sources](#the-same-plugin-in-two-sources)). Choosing it downloads the package from the source and, when
every check passes, opens the same review as an uploaded package: what the plugin asks for, its
signature, and the source it comes from. Approving and rejecting it work as for an upload. The
Store runs one install at a time.

### What is checked before the review

The package must be the one the source's listing describes, as the last good sync stored it:

- **The version.** It must still be a stable version of the plugin in the listing, or a beta one
  when the source offers [beta versions](#beta-versions). If a sync
  replaced the listing since the Store was loaded, the install is refused with
  `market_listing_changed`; load the Store again. A plugin the source no longer lists, or lists
  without such a version, is `market_listing_not_found`.
- **The size.** A package whose listed size is above `PLUGINS_MAX_PACKAGE_MB` is refused with
  `package_too_large` before anything is downloaded. The download must then be exactly the
  listed size.
- **The SHA-256.** The downloaded bytes must hash to the listed SHA-256.
- **The manifest.** The package passes every check an upload passes, and its plugin id and
  version must be the listing's.
- **The signature.** The package must be signed with a key you pinned for this source.
  Unsigned, or signed with any other key, it is refused with `market_package_untrusted`, even
  when that key is in `PLUGINS_TRUSTED_SIGNING_KEYS`. A package from a market is therefore never
  offered as Untrusted. Keys you trust for uploads do not count for a market package, and a
  market's key does not count for uploads ([Trust and
  signing](../explanation/trust-and-signing.md#packages-installed-from-a-market)).

A size or SHA-256 that does not match, or a manifest that names another plugin or version, is
`market_package_mismatch`. Nothing is stored after a refused check. A refusal can mean the market
was tampered with; EpicStaff records each one in its audit log with its code.

The plugin's identifier must also be free: a plugin installed from an upload or from any source,
or a package of it waiting for review that was uploaded or comes from another source, refuses the
install with `plugin_identifier_taken`, and the message says which. A package from the same
source waiting for review is replaced, as a new upload replaces one.

When you approve, the signature is checked again with the keys the source pins at that moment.
If the key that signed the package is no longer pinned, approving is refused with
`market_package_untrusted`; if the source was removed in the meantime, with
`market_source_removed`. Approving an update also checks again that the package comes from the
source the plugin is bound to (`plugin_identifier_taken` if not). Reject the package.

### The source a plugin is bound to

An approved plugin remembers the source it was installed from. The review and the plugin's page
show it. From then on it is updated from that source only, signed with that source's keys
([Update a plugin from its source](#update-a-plugin-from-its-source)).

Uploading a package of it is refused with `plugin_bound_to_market`, since an upload would bypass
both the source and its key. While the source exists, the message says to update the plugin from
its market source on the plugin's page.

When the source is removed, the plugin keeps running and shows **Source removed: updates
unavailable**. It is not offered updates from any source, and adding a source with the same
address again does not bind it again: whoever holds that address later, a new owner of an
expired domain for example, would otherwise become the plugin's update channel. An upload is
still refused, and the message says the source was removed, so the plugin cannot be updated. To
move it to another version, [delete it permanently](../explanation/lifecycle.md#deleting-a-plugin),
which also deletes its data, and install it again.

### The same plugin in two sources

Two markets can list a plugin with the same id, for example its publisher's own market and a
curated one. The Store shows each listing on its own, each marked with its source, with its own
page, versions and changelogs: EpicStaff does not merge them or pick one.

A deployment installs a plugin id once, so it can come from one of them only. Once it is
installed from one source, it is bound to that source ([The source a plugin is bound
to](#the-source-a-plugin-is-bound-to)):

- **Install is disabled on the other listings**, with the reason, for SuperAdmins: the plugin is
  **Installed from** the source it came from, from an uploaded package, or from a source that was
  removed since. Installing anyway is refused with `plugin_identifier_taken`. The same holds while
  a package of the plugin from another source, or an uploaded one, waits for review: the listing
  says that **a package from** that source, or **an uploaded package, is waiting for review**.
  Approve or reject that package on the plugin's page first.
- **Updates come only from the bound source.** Another source listing a higher version offers no
  update, and a source that updates automatically updates only the plugins bound to it, never one
  installed from another source ([Update policy](#update-policy)).
- **Organizations act on the bound listing.** Only that listing's page shows the plugin's status
  in the organization and **Add to organization…**, **Remove from organization…** or **Request**.
  The other listings show no status, and their page says `Installed from <source>.`, with the link
  **Open that listing** to add or request it there ([Add plugins to an organization](organization-plugins.md)). Either way the
  organization gets the one installed plugin.

Members see the same listings and the same link, but not the install reasons: whether a package
waits for review is for SuperAdmins.

**Switching to the other source.** A plugin cannot move to another source while it is installed:
EpicStaff never takes updates for it from a source whose keys did not sign it. The disabled
**Install** says `To switch, delete it permanently on its page in Plugins first.`: [delete it
permanently](../explanation/lifecycle.md#deleting-a-plugin), which deletes its data in every
organization, then install it from the other source and add it to the organizations again.

## Update a plugin from its source

**When an update is offered.** The plugins list marks a plugin **Update available** with the
version, and its page shows **Version X is available from** the source, with **Review update**,
when all of these hold:

- the plugin is installed from a source that still exists;
- that source's index still has the plugin, listed in the Store or
  [not](#deprecated-versions-and-unlisted-plugins);
- one of its stable versions, or beta ones when the source offers [beta
  versions](#beta-versions), is newer than the installed version, or than the version an upgrade
  in progress moves to (SemVer order, build metadata aside: `0.1.0+2` is not newer than
  `0.1.0`), and the source has neither revoked nor deprecated it.

The newest such version is offered. A revoked or deprecated version is never offered: if the newest
is one, the next newer one that is not is offered, or none. Nothing is offered for a plugin that is
no longer in the source's index at all. Only the bound source is read: another
source listing the same plugin id with a higher version offers nothing, and installing from it is
refused with `plugin_identifier_taken`.

**Installing it.** **Review update** installs that version from the source exactly as a first
install does ([What is checked before the review](#what-is-checked-before-the-review)), and
opens the upgrade review of an uploaded new version: what the plugin asks for beyond the
installed version (new access, outbound hosts and public paths) is marked there and must be
acknowledged before you approve. The package must be signed with a key the bound source pins;
keys in `PLUGINS_TRUSTED_SIGNING_KEYS` do not count. A version that is not newer is refused with
`plugin_version_not_newer` before anything is downloaded.

The button is disabled, with the reason, when the source's index has expired, when an upgrade is
in progress, or when a version already waits for review. **The index must not have expired**: an
expired index still shows the update, marked as expired, but installing it is refused with
`market_index_expired` until a sync accepts a fresh index.

**Approving it** checks again that the package comes from the plugin's source, with the keys the
source pins at that moment and its revocations: a version revoked since the download is refused
(`market_release_revoked`), one whose key is no longer pinned too (`market_package_untrusted`),
and so is one whose source was removed (`market_source_removed`). Then the upgrade runs as for an
uploaded new version: the plugin's database is backed up before its migrations, and the plugin's
`upgrade` hook runs.

**Every organization moves to the new version.** A deployment runs one version of a plugin, so
the update applies to every organization that has the plugin added, at once. The plugin stays
bound to the same source.

### How long a download may take

A package download has 240 seconds in all, from looking up the market's host to the last byte;
each step keeps its own shorter limit ([Fetching](../reference/market-protocol.md#fetching)). A
download that passes its limit, is redirected or is answered compressed is refused with
`market_unreachable`. EpicStaff's nginx waits up to 300 seconds for the install request, as it
does for an upload; a proxy in front of EpicStaff must wait as long. Like an upload, an install
keeps one of EpicStaff's API workers busy for as long as it runs.

## Update policy

Each source has an update policy, in the **Updates** column of **Sources**: **Manual**, the
default, or **Automatic when nothing new**. Only SuperAdmins change it. Switching to automatic
asks you to confirm. The change is recorded in the audit log and takes effect at the source's
next sync; an upgrade already started goes on. Through the API, send `PATCH
/api/admin/plugin-market-sources/<id>/` with `{"update_policy": "manual"}` or
`{"update_policy": "automatic"}`.

**Manual.** A newer version is offered on the plugin's page and waits for you ([Update a plugin
from its source](#update-a-plugin-from-its-source)).

**Automatic when nothing new.** After each sync the source accepts, EpicStaff updates each
plugin bound to it, by itself, to the source's newest release on the stable channel that is neither
revoked nor deprecated (a pre-release such as `1.2.0-rc.1` is skipped, whatever channel the market
put it on), when all of these hold:

- the plugin is running, has no upgrade open (a failed one included) and no package waiting for
  review;
- the source's index has not expired;
- no automatic update has tried that version before, and no automatic upgrade went to it;
- the version's review shows none of the reasons below.

It goes through the same steps as **Review update**: the download and every check before the
review ([What is checked before the review](#what-is-checked-before-the-review)), then the
approval, which checks what the version asks for again, then the upgrade. A plugin with a backend
goes offline in every organization while it upgrades, as for any upgrade, at a time you did not
choose. At most 5 plugins are updated per sync, in order of identifier; the others wait for the
next sync.

A version waits for your review when its review shows any of these, compared with the installed
version:

| Reason | Shown as | The version |
|---|---|---|
| `access` | New access | Asks for access to EpicStaff the installed version does not have |
| `outbound_hosts` | New outbound hosts | Reaches outbound hosts the installed version may not |
| `public_paths` | New public addresses | Adds or widens public paths |
| `user_permissions` | New user permissions | Adds user permissions |
| `user_permission_defaults` | Permissions granted to more roles | Changes which roles get a user permission by default |
| `settings` | New settings | Adds settings, or has a required setting with no usable value |
| `database` | Adds a database | Has a database the installed version does not |
| `backend` | Adds a backend | Has a backend the installed version does not |
| `signer` | Signer changed | Is signed with another key than the installed version, or is Trusted where the installed version is not, or the reverse |
| `build_origin_changed` | Now built by the developer | Was built and uploaded by the developer, where the installed version was built by the market from source, or came from a market before build origins were recorded |
| `navigation` | App menu changed | Changes the app's menu in any way: an entry's label, path, icon file or permission, their order, or a menu added or dropped |
| `name` | Name changed | Has another name |
| `description` | Description changed | Has another description |
| `publisher` | Publisher changed | Names another publisher, or another publisher address |
| `icons` | Icons changed | Has a plugin icon or a menu icon whose image differs, or a new menu icon. Images are compared by content, so an icon redrawn under the same file name counts |
| `texts` | Texts reworded | Words differently a text EpicStaff shows for something both versions declare: a user permission's description, a setting's label, description or allowed values, or the reason given for an access declaration or an outbound host |
| `migrations` | Database migrations | Brings new database migrations |
| `upgrade_hook` | Upgrade hook | Has an `upgrade` hook |

The menu, the name, the description, the publisher, the icons and the texts add no access
either, but EpicStaff shows them in its own pages: the sidebar, the Apps list, the role editor,
the settings form and the review itself. A version that could change them unreviewed could make
the plugin pass itself off as EpicStaff, for example with a "Change password" entry under
EpicStaff's name and logo ([A plugin chooses what EpicStaff's own sidebar
shows](../explanation/accepted-risks.md#a-plugin-chooses-what-epicstaffs-own-sidebar-shows)). So
any change to what EpicStaff shows about a plugin always waits for your review.

`migrations` and `upgrade_hook` add no access either: a failure after a migration or an upgrade
hook cannot be undone by cancelling, so EpicStaff could not bring the previous version back by
itself. A change of limits, a new `install` or `org_removed` hook, and anything the version no
longer asks for do not hold it.

**What you see.**

| Outcome | Plugins list | What happens |
|---|---|---|
| Waiting for the next sync | **Update available** · *X* — installs automatically on a coming sync | Nothing yet |
| Started | The upgrade is marked **Started automatically** | It runs as any upgrade. The audit log names the system as the actor, marked automatic, and the plugin's activity names **Platform (automatic)** |
| Held | **Update available** · *X* — needs review | The system rejects the package it downloaded, so nothing waits for review, and records the version as held, with its reasons, shown on the plugin's page. The plugin stays on its version. No email is sent. **Review update** installs it as any update |
| Failed | **Automatic update to** *X* **failed** | The plugin's page shows what happened, and SuperAdmins are emailed |

**When an automatic update fails.** A refused download or check, or a refused approval, leaves
the plugin as it was. An upgrade that fails later is cancelled by EpicStaff at the `manager`
service's next check, within about 5 minutes, and the previous version runs again. EpicStaff
never cancels an upgrade a person started. A person who takes over a failed automatic upgrade,
by choosing **Retry** or approving a newer version in its place, makes it theirs: it is no
longer marked automatic, and EpicStaff never cancels it by itself. One a person has started to
restore is left for you too, and so is one EpicStaff could not cancel; the email says so.

The failure email goes to every active SuperAdmin who has an email address, through a real SMTP
relay only, as for the other market emails: one email for the failures one sync finds, and one
for the upgrades one check of the `manager` service follows up, naming each plugin, the version,
the market and what happened. Each failed version is
emailed once. EpicStaff never tries a held or failed version again by itself, nor a version an
automatic upgrade already went to; a newer version from the market is tried as usual. **Review
update** still installs any of them by hand.

Nothing is recorded, and the next sync tries again, when the market could not be reached. An
expired index installs nothing (the stale email covers it). When you act on the plugin while an
automatic update is under way, by reviewing an update yourself, approving or rejecting a
package, or uninstalling the plugin, the automatic update steps aside and leaves your action as
it is. A package the system downloaded and left waiting for review, because a run was
interrupted, is rejected by the system on a later run.

An automatic update trusts the market's key for code changes that add no new access ([Accepted
risks](../explanation/accepted-risks.md#automatic-updates-trust-the-markets-key)).

## Remove it

Removing a source deletes it, its pinned and proposed keys, its read token, its listing and the
images no other source's listing uses. Plugins already installed from it stay installed and keep running; they still show
the source's address, marked as removed, and get no more updates ([The source a plugin is bound
to](#the-source-a-plugin-is-bound-to)). A
package from the source still waiting for review can no longer be approved
(`market_source_removed`): reject it. A source removed while one of its packages downloads ends
that install with `market_source_not_found`, and nothing is stored. A revocation warning on a
plugin installed from the source stays, with the market's name ([A revoked version you
run](#a-revoked-version-you-run)). Automatic updates from the source stop; an upgrade already
started goes on.

## What EpicStaff fetches, and from where

EpicStaff fetches the three JSON files and their signatures from the market's address (two files
when you check a market before adding it, six when you add it and on a sync), the images of the
listing after a sync ([Browse the Store](#browse-the-store)), and one package for each install or
update from the Store. It fetches only from addresses on the public internet: an address that resolves to a
loopback, private or link-local network is refused, as is plain HTTP. The one exception is a source
on the internal network ([A market on your internal
network](#a-market-on-your-internal-network)). It follows no redirect,
refuses a compressed answer, and uses no proxy from its environment, so a deployment that reaches
the internet only through a proxy cannot use markets yet. For a source with a read token, every
one of these requests carries it, and only these ([Private
markets](../reference/market-protocol.md#private-markets)).

Each file has a size cap ([Layout](../reference/market-protocol.md#layout)) and 20 seconds from
looking up the host to its last byte, and reading the files for a check or sync has 45 seconds in
all; each step within a file has a shorter limit of its own
([Fetching](../reference/market-protocol.md#fetching)). A package has its listed size as its cap
and 240 seconds ([How long a download may take](#how-long-a-download-may-take)). A request that
passes a time limit stops and is reported as `market_unreachable`, naming the file.

In [plugin development mode](../how-to/local-development.md), plain HTTP and local addresses are
accepted, so you can try a market served from your own machine.
