# Add a market source

A market source is a [market](../reference/market-protocol.md) a deployment pulls its plugin
listing from. Adding one pins the market's signing key: from then on, EpicStaff accepts the
market's files only when that key signed them. This page is for SuperAdmins; the plugin platform
must be on ([Enable the plugin platform](enable-plugins.md)).

Market sources are deployment-wide, like installed plugins: every SuperAdmin sees the same ones,
and organizations do not have their own. Only SuperAdmins see or change them, and only signed in
to EpicStaff: API keys are refused, a SuperAdmin's included. Everyone in an organization can
browse what the sources list ([Browse the Store](#browse-the-store)); only a SuperAdmin installs.

## Before you add a market

Get three things from the market's operator, through a channel you already trust (their website
over HTTPS, a signed e-mail, in person):

- the market's address, an `https://` URL;
- its signing key's **key id**, 16 hexadecimal digits such as `41B1052724E3F245`;
- the key's **fingerprint**, such as `SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0`.

The fingerprint is what proves the key: the key id is chosen at random, so anyone can make a key
with the same id, but not one with the same fingerprint. A market operator gets both from
`epicstaff-plugin keygen` or `epicstaff-plugin market check`.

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

### Private markets

A market whose `market.json` says `"access": "token"` is private: only holders of a read token it
issues may read it. This version of EpicStaff cannot send a read token, so it refuses to add a
private market. **Check market** still shows who the market is, says it is private, and does not
offer **Add source**; adding it through the API is refused too, with `market_private_unsupported`,
and nothing is saved.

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
that fails, or is slow, never holds up the others.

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
| Scheduled sync overdue | The next scheduled sync is more than 15 minutes late. Scheduled syncs are started by the `manager` service, so it is most likely not running: check `docker compose ps`. **Sync now** still works without it |
| Stale | The listing's index is past its `expires_at`: nothing installs from the source until a sync accepts a fresh index ([Old, expired and revoked listings](#old-expired-and-revoked-listings)) |

A sync that never finishes, because its container stopped for example, is recorded as failing
with `market_sync_error` (`The last sync stopped before it finished`) 15 minutes after it
started, and the source is synced again on schedule.

Common reasons for a failing sync:

- `market_signature_invalid`: a file changed after it was signed, or was signed with a key you
  have not pinned. A market that rotated its key needs to be removed and added again for now.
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

Not yet: a revoked release you already installed isn't marked. A later version of EpicStaff is
planned to do it.

## Browse the Store

The **Plugin store** lists the plugins of every source. Members find it through **Browse
plugins** in the Apps list; SuperAdmins also from **Plugin market**, next to **Sources**.

**Who may browse.** Everyone signed in to EpicStaff who belongs to an organization: Viewers,
Members and Org Admins, and SuperAdmins, also outside any organization. The catalogue is the same
for everyone. The only thing that depends on who looks is whether the plugin is added to the
organization they are working in; nobody sees another organization's plugins. API keys, a
SuperAdmin's included, and plugins' own credentials are refused: the Store is a page for people.
Only a SuperAdmin sees **Install**.

**What it shows.** Search by name, summary, plugin id or publisher; filter by source, category,
**Installed** (installed on this deployment from that source) and **In my organization** (added
to the organization you are working in). A plugin installed from an upload is not shown as
installed in the Store, since it did not come from a source. Each plugin has a page with its
description, screenshots, what it asks for in plain words (permissions, access to EpicStaff,
outbound hosts, a database of its own), the review warnings, the market's checks and review, the
commit it was built from, its stable versions with their changelogs (revoked versions marked),
what data it sends where, and its links. Beta versions are not shown. Market text is shown with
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

## Install a plugin from the Store

A SuperAdmin sees, for each plugin in the Store, whether it is installed, and otherwise an
**Install** button for its latest stable version. Choosing it downloads the package from the source and, when
every check passes, opens the same review as an uploaded package: what the plugin asks for, its
signature, and the source it comes from. Approving and rejecting it work as for an upload. The
Store runs one install at a time.

### What is checked before the review

The package must be the one the source's listing describes, as the last good sync stored it:

- **The version.** It must still be a stable version of the plugin in the listing. If a sync
  replaced the listing since the Store was loaded, the install is refused with
  `market_listing_changed`; load the Store again. A plugin the source no longer lists, or lists
  without a stable version, is `market_listing_not_found`.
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

## Update a plugin from its source

**When an update is offered.** The plugins list marks a plugin **Update available** with the
version, and its page shows **Version X is available from** the source, with **Review update**,
when all of these hold:

- the plugin is installed from a source that still exists;
- that source's listing of the plugin is listed and has a stable version;
- one of its stable versions is newer than the installed version, or than the version an upgrade
  in progress moves to (SemVer order, build metadata aside: `0.1.0+2` is not newer than
  `0.1.0`), and the source has not revoked it.

The newest such version is offered. A revoked version is never offered: if the newest is
revoked, the next newer one that is not is offered, or none. Beta versions are not offered, nor
is anything for a plugin the source no longer lists. Only the bound source is read: another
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

## Remove it

Removing a source deletes it, its pinned key, its listing and the images no other source's
listing uses. Plugins already installed from it stay installed and keep running; they still show
the source's address, marked as removed, and get no more updates ([The source a plugin is bound
to](#the-source-a-plugin-is-bound-to)). A
package from the source still waiting for review can no longer be approved
(`market_source_removed`): reject it. A source removed while one of its packages downloads ends
that install with `market_source_not_found`, and nothing is stored.

## What EpicStaff fetches, and from where

EpicStaff fetches the three JSON files and their signatures from the market's address (two files
when you check a market before adding it, six when you add it and on a sync), the images of the
listing after a sync ([Browse the Store](#browse-the-store)), and one package for each install or
update from the Store. It fetches only from addresses on the public internet: an address that resolves to a
loopback, private or link-local network is refused, as is plain HTTP. It follows no redirect,
refuses a compressed answer, and uses no proxy from its environment, so a deployment that reaches
the internet only through a proxy cannot use markets yet.

Each file has a size cap ([Layout](../reference/market-protocol.md#layout)) and 20 seconds from
looking up the host to its last byte, and reading the files for a check or sync has 45 seconds in
all; each step within a file has a shorter limit of its own
([Fetching](../reference/market-protocol.md#fetching)). A package has its listed size as its cap
and 240 seconds ([How long a download may take](#how-long-a-download-may-take)). A request that
passes a time limit stops and is reported as `market_unreachable`, naming the file.

In [plugin development mode](../how-to/local-development.md), plain HTTP and local addresses are
accepted, so you can try a market served from your own machine.
