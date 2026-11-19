# Add a market source

A market source is a [market](../reference/market-protocol.md) a deployment pulls its plugin
listing from. Adding one pins the market's signing key: from then on, EpicStaff accepts the
market's files only when that key signed them. This page is for SuperAdmins; the plugin platform
must be on ([Enable the plugin platform](enable-plugins.md)).

Market sources are deployment-wide, like installed plugins: every SuperAdmin sees the same ones,
and organizations do not have their own. Only SuperAdmins see or change them, and only signed in
to EpicStaff: API keys are refused, a SuperAdmin's included.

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
   list, checks them with that key, and remembers how recent they are: every later sync must be
   at least as recent. If either is refused, nothing is saved.

Then sync the source to load its listing. The **Store** tab lists the plugins of every source:
their name, latest stable version and source.

### Private markets

A market whose `market.json` says `"access": "token"` is private: only holders of a read token it
issues may read it. This version of EpicStaff cannot send a read token, so it refuses to add a
private market. **Check market** still shows who the market is, says it is private, and does not
offer **Add source**; adding it through the API is refused too, with `market_private_unsupported`,
and nothing is saved.

## Sync

**Sync now** reads the market's three files again. A sync replaces the source's listing only when
every file verifies with the pinned key and follows the [market
protocol](../reference/market-protocol.md#what-epicstaff-checks); otherwise the source keeps its
last good listing and shows why the sync failed.

| Status | Meaning |
|---|---|
| Never synced | Added, not synced yet |
| OK | The last sync replaced the listing |
| Failing | The last sync was refused; the reason and its [code](../reference/error-codes.md#plugin-market-codes) are shown. The listing is the last good one |

Common reasons for a failing sync:

- `market_signature_invalid`: a file changed after it was signed, or was signed with a key you
  have not pinned. A market that rotated its key needs to be removed and added again for now.
- `market_unreachable`: the market did not answer in time, answered with an error, redirected,
  or answered compressed. A redirect is shown with its target; if the market moved, remove the
  source and add the new address. A compressed answer means the market's server compresses files
  on the fly; its operator has to serve them as they are.
- `market_invalid`: a file breaks the protocol; the problems are listed. Tell the market's operator.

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
- Past the index's expiry (`expires_at`) the plugins stay listed, but none installs from the source
  until a sync accepts a fresh index.

Not yet: a revoked release you already installed isn't marked, and an expired source isn't marked
stale or announced. A later version of EpicStaff is planned to do both.

## Install a plugin from the Store

The **Store** tab shows, for each plugin, whether it is installed, and otherwise an **Install**
button for its latest stable version. Choosing it downloads the package from the source and, when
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
`market_source_removed`. Reject the package.

### The source a plugin is bound to

An approved plugin remembers the source it was installed from. The review and the plugin's page
show it. Updating a plugin from its market comes in a later version of EpicStaff. Until then a
plugin installed from a source cannot be changed by uploading a package (`plugin_bound_to_market`):
to install another version, [delete the plugin](../explanation/lifecycle.md#deleting-a-plugin),
which also deletes its data, and install it again.

### How long a download may take

A package download has 240 seconds in all, from looking up the market's host to the last byte;
each step keeps its own shorter limit ([Fetching](../reference/market-protocol.md#fetching)). A
download that passes its limit, is redirected or is answered compressed is refused with
`market_unreachable`. EpicStaff's nginx waits up to 300 seconds for the install request, as it
does for an upload; a proxy in front of EpicStaff must wait as long. Like an upload, an install
keeps one of EpicStaff's API workers busy for as long as it runs.

## Remove it

Removing a source deletes it, its pinned key and its listing. Plugins already installed from it
stay installed and keep running; they still show the source's address, marked as removed. A
package from the source still waiting for review can no longer be approved
(`market_source_removed`): reject it. A source removed while one of its packages downloads ends
that install with `market_source_not_found`, and nothing is stored.

## What EpicStaff fetches, and from where

EpicStaff fetches the three JSON files and their signatures from the market's address (two files
when you check a market before adding it, six when you add it and on a sync), and one package for each install from
the Store. It fetches only from addresses on the public internet: an address that resolves to a
loopback, private or link-local network is refused, as is plain HTTP. It follows no redirect,
refuses a compressed answer, and uses no proxy from its environment, so a deployment that reaches
the internet only through a proxy cannot use markets yet.

Each file has a size cap ([Layout](../reference/market-protocol.md#layout)) and 20 seconds from
looking up the host to its last byte, and the whole check or sync has 45 seconds in all; each
step within a file has a shorter limit of its own
([Fetching](../reference/market-protocol.md#fetching)). A package has its listed size as its cap
and 240 seconds ([How long a download may take](#how-long-a-download-may-take)). A request that
passes a time limit stops and is reported as `market_unreachable`, naming the file.

In [plugin development mode](../how-to/local-development.md), plain HTTP and local addresses are
accepted, so you can try a market served from your own machine.
