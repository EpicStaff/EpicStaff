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
   saves nothing; start again and compare again.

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

### What a sync does not check yet

A sync records the index's expiry (`expires_at`) and the sequence numbers of the index and the
revocation list, but does not act on them yet. An expired index is still accepted and its plugins
stay listed without a warning, and an older, validly signed index served again is accepted and
replaces a newer listing. Revocations are verified but nothing is marked revoked. A later version
of EpicStaff is planned to refuse an older index and to mark an expired one as stale; until then,
check with the market's operator if a listing looks older than you expect.

## Remove it

Removing a source deletes it, its pinned key and its listing. Plugins already installed from it
stay installed.

## What EpicStaff fetches, and from where

EpicStaff fetches the three JSON files and their signatures from the market's address (two files
when you check a market before adding it, six on a sync), and only from addresses on the public
internet: an address that resolves to a loopback, private or link-local network is refused, as is
plain HTTP. It follows no redirect, refuses a compressed answer, and uses no proxy from its
environment, so a deployment that reaches the internet only through a proxy cannot use markets
yet.

Each file has a size cap ([Layout](../reference/market-protocol.md#layout)) and 20 seconds from
looking up the host to its last byte, and the whole check or sync has 45 seconds in all; each
step within a file has a shorter limit of its own
([Fetching](../reference/market-protocol.md#fetching)). A request that passes a limit stops and
is reported as `market_unreachable`, naming the file.

In [plugin development mode](../how-to/local-development.md), plain HTTP and local addresses are
accepted, so you can try a market served from your own machine.
