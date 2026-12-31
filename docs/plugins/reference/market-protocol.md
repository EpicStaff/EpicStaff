# Market protocol

A **market** is a set of signed static files that lists plugins and serves their packages. An
EpicStaff deployment adds a market by its address, pins the market's signing key, and pulls the
files from then on: nothing is pushed to a deployment, and a market needs no server of its own.
Any HTTPS host that serves files exactly as they are works: a web server, a bucket, a Git
hosting service's raw files.

This page is the contract between a market and EpicStaff, version 1. The models are in the
Python SDK, `epicstaff_plugin.contracts.market`, and published as JSON Schema:
[`market.schema.json`](market/market.schema.json), [`index.schema.json`](market/index.schema.json)
and [`revocations.schema.json`](market/revocations.schema.json). To build a market, see [Publish
a market](../how-to/publish-a-market.md); to add one to EpicStaff, see [Add a market
source](../operator/add-a-market-source.md).

## Layout

```
<market address>/
├── market.json            market.json.minisig
├── index.json             index.json.minisig
├── revocations.json       revocations.json.minisig
└── packages/<plugin id>/
    ├── <version>.esplugin
    └── media/<sha256>.<png|svg|jpg|jpeg|webp>
```

The market address is an `https://` URL without user name, password, query or fragment, at most
2048 characters. EpicStaff reads the three JSON files and their signatures from that address
with these fixed names; every other path (packages, icons, screenshots) comes from `index.json`
and is relative to the address. The `packages/` layout above is what `epicstaff-store market`
writes; a market may put packages and images at any path the index names.

| File | At most | What it holds |
|---|---|---|
| `market.json` | 64 KiB | Who the market is, and its signing keys |
| `index.json` | 16 MiB | Every plugin the market lists, with every version |
| `revocations.json` | 1 MiB | Versions the market pulled back |
| each `.minisig` | 4096 bytes | The signature of the file it is named after |

A market never writes a larger file, and EpicStaff stops reading one as soon as it passes the
cap. Every file is UTF-8 JSON holding one object, with no key repeated and no `NaN` or
`Infinity`.

## Rules for every file

- `protocol` is `1`, the number. EpicStaff refuses a file with any other `protocol`: another
  whole number is `market_protocol_unsupported` ([Versioning](#versioning)); a missing one, or
  one that is not a whole number (`"1"`, `true`), is `market_invalid`.
- A field a version of EpicStaff does not know is ignored, at the top of a file and in every
  entry, so a newer market that only adds optional fields still reads. The parts copied from a
  plugin's manifest (`platform`, `access`, `user_permissions`, `outbound_hosts`, `database`) follow
  the [manifest's](manifest.md) own rules, unknown fields refused. An `index.json` entry that
  breaks them is skipped ([Versioning](#versioning)).
- A **timestamp** is RFC 3339 with a time zone: `2026-11-17T10:00:00Z` or
  `2026-11-17T12:00:00+02:00`. A bare date or a Unix time is refused.
- A **path** is relative to the market address: `/`-separated segments of letters, digits, `.`,
  `_`, `~`, `+` and `-`, without a `.` or `..` segment, a leading `/`, a scheme, a query, a
  fragment or a `%` escape.
- A **sha256** is 64 lower-case hexadecimal digits.
- A **media reference** is `{path, sha256, size, caption?}`: where an image is, the SHA-256 and
  byte size it must have (`size` at least 1), and, for a screenshot, a caption of 1–160
  characters on one line ([Images](#images)).
- A **sequence** is a whole number from 1 to 2^63 − 1.
- An **https URL** starts with `https://`, has a host and no user name or password, at most 2048
  characters.

## `market.json`

| Field | Required | Meaning |
|---|---|---|
| `protocol` | yes | `1` |
| `name` | yes | The market's name, 1–64 characters, no control characters. `index.json` repeats it |
| `description` | no | 1–500 characters |
| `homepage` | no | An https URL |
| `contact` | no | An e-mail address or URL to reach the market's operator, 1–254 characters |
| `access` | no | `public` (default) or `token`: a private market. Its host asks for `Authorization: Bearer <token>` on every request for `market.json`, `index.json`, `revocations.json`, their signatures and packages; images may be served without it ([Private markets](#private-markets)). The host enforces it, not this field: EpicStaff sends a source's read token whatever `access` says |
| `signing_keys` | yes | 1–8 keys, each `{key_id, public_key, status}`, key ids distinct, at least one `active` |

A signing key:

| Field | Meaning |
|---|---|
| `key_id` | 16 upper-case hexadecimal digits, as minisign shows the key's id. Must be `public_key`'s id |
| `public_key` | The minisign public key in its one-line form, `RW` and 54 more characters |
| `status` | `active`: the market's current key; during a [key rotation](#key-rotation) it takes over signing when the rotation finishes. `retiring`: the key being replaced; it keeps signing until the rotation finishes, then leaves `market.json` |

## `index.json`

| Field | Required | Meaning |
|---|---|---|
| `protocol` | yes | `1` |
| `market` | yes | The `name` of the market's `market.json` |
| `generated_at` | yes | When this index was written |
| `expires_at` | yes | Until when it may be used; after `generated_at`. A market publishes again before then. Past it, EpicStaff still lists the plugins but installs none from the source, marks the source stale and emails its SuperAdmins ([Expiry and replay](#expiry-and-replay)). Make it many times a deployment's sync interval (an hour by default); the SDK's 30 days is fine |
| `sequence` | yes | Grows with every publication and never goes down. EpicStaff refuses one lower than the last it accepted ([Expiry and replay](#expiry-and-replay)) |
| `revocations_sequence` | yes | The `sequence` of the `revocations.json` the market had published when it signed this index. EpicStaff refuses a `revocations.json` with a lower `sequence` ([Expiry and replay](#expiry-and-replay)). Publishing a new `revocations.json` therefore means publishing a new index too |
| `plugins` | no | The plugins, each listed once by `id` |

A plugin:

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | The plugin's identifier, the manifest's `id` |
| `name` | yes | 1–64 characters |
| `summary` | yes | One line for the store, 1–160 characters |
| `description` | no | Markdown, at most 20000 characters |
| `publisher` | yes | `{name, url?, git_account?}`: who publishes it, as the market shows it |
| `categories`, `tags` | no | At most 5 and 20 distinct names of lower-case letters, digits and `-` (1–32 characters) |
| `icon` | no | A media reference to a PNG or SVG of at most 64 KiB ([Images](#images)) |
| `screenshots` | no | At most 10 media references to PNG, JPEG or WebP images of at most 1 MiB each, in the order the Store shows them ([Images](#images)) |
| `homepage`, `support_url`, `privacy_policy_url`, `repository` | no | https URLs |
| `data_disclosure` | no | Markdown, at most 5000 characters: what data the plugin sends where |
| `listed` | no | `true` (default). `false` keeps the plugin out of the store |
| `versions` | yes | At least one version; no version twice, build metadata aside (`1.0.0` and `1.0.0+2` are the same version) |

A version:

| Field | Required | Meaning |
|---|---|---|
| `version` | yes | The manifest's `version` (SemVer 2.0) |
| `channel` | no | `stable` (default) or `beta` |
| `released_at` | yes | When it was published |
| `package` | yes | `{path, sha256, size}`: where the `.esplugin` file is, and the SHA-256 and byte size it must have |
| `source` | no | `{repository, commit, tag?, tag_signed_by?, visibility?}`: the https repository and the commit (40 or 64 lower-case hexadecimal digits) it was built from |
| `source.visibility` | no | `public` or `private`: what the Git host reported about the repository when the market built the version. Absent means unknown. A `private` source can't be checked by whoever reads the index, so the market's review is what they trust. Any other value makes the version unreadable, and EpicStaff leaves it out like any entry it cannot read |
| `platform` | yes | Copied from the manifest |
| `access`, `user_permissions`, `outbound_hosts`, `database` | `user_permissions` yes | Copied from the manifest, so EpicStaff can show what the plugin asks for before anyone downloads it. At most 100 `access` declarations, 6 `user_permissions` (one per action, as in the manifest) and 100 `outbound_hosts` (the manifest's own cap) |
| `changelog` | no | Markdown, at most 20000 characters |
| `deprecated` | no | `{message}`: why it should no longer be installed |
| `review` | no | `{mode: automatic or human, reviewed_at}` |
| `checks` | no | `{passed}`: the outcome of the market's automatic checks |
| `build` | no | `{by, declared_source?}`: who built the package ([Who built a version](#who-built-a-version)). Absent: not stated |

The latest version of a plugin on a channel is its highest version in SemVer order, with
[the same precedence](compatibility-and-versioning.md) EpicStaff uses for uploads.

### Who built a version

A market either builds a package from source itself, or takes one the developer built, signed
and uploaded, checks and reviews it, and publishes it re-signed with the market's key. `build`
says which. Every package a market lists is signed by the market's key either way; the
developer's own signature is never published.

| Field | Required | Meaning |
|---|---|---|
| `build.by` | yes | `market`: the market built the package from the version's `source`. `developer`: the developer built and uploaded it |
| `build.declared_source` | no | `{repository, commit}`: the https repository and the commit (40 or 64 lower-case hexadecimal digits) the developer says the package was built from. Nobody checked it: the market never fetches it |

The rules, which a reader applies to each version entry (an entry that breaks one is left out,
like any entry it cannot read):

- `by` is a string. `market` and `developer` are the builders this version of the protocol
  knows; a reader takes any other string as one a later version added and reads the version as
  if `build` were absent, so the version stays listed. A `by` that is not a string, or a missing
  `by`, makes the version unreadable;
- a version with `by: developer` has no `source`. A repository the developer names goes in
  `declared_source`, never in `source`: an older reader shows `source` as where the package was
  built from;
- `declared_source` is allowed only with `by: developer`;
- an absent `build` says nothing about who built the package. A market built by hand with the
  SDK may leave it out; a market service always sets it.

The field is optional and adds nothing an older EpicStaff must read: it ignores `build`, and the
protocol stays at 1.

**How a reader labels a version:**

| `build` | Label | Also shown |
|---|---|---|
| `{by: market}` | "Built by the market from source" | `source`, as "Built from" |
| `{by: developer}` | "Built by the developer" | `declared_source`, when present, as "Declared source", labelled "declared by the developer, not verified" |
| absent | No build label | `source`, as "Built from", when present |

A declared source is never shown as verified, nor as the source a package was built from.

## Key proof

A market service that takes uploads accepts a package only when it is signed by a key registered
to the uploader's account, and registers a key only with a proof that the developer holds its
secret key. The proof is bound to one market, one account and one challenge:

| Part | Exactly |
|---|---|
| Challenge line | `market-key-proof origin=<origin> developer=<developer id> nonce=<nonce>`, single spaces, in this order. `<origin>` is the market's own origin: `https://`, a lower-case host of letters, digits, `.` and `-`, and a port only when it is not 443, with nothing after it (`http://localhost` or `http://127.0.0.1` for a market in development). `<developer id>` is 1–64 letters, digits, `.`, `_` or `-`, starting with a letter or digit. `<nonce>` is 32 to 128 lower-case hexadecimal digits, an even number |
| Signed message | The challenge line in UTF-8 followed by one line feed (`\n`), and nothing else |
| Signature | A minisign signature over the pre-hashed message (algorithm `ED`), as [Signatures](#signatures) describes; a legacy, not pre-hashed one is refused |
| Trusted comment | The challenge line itself, without the line feed |
| The market's `challenge` field | The trusted comment followed by `\n`: the exact bytes to sign. A file holding them signs the same with `minisign -S -m <file> -t "<challenge line>"` |

`epicstaff-store market dev keys register` makes such a proof and registers the key in one step, and `market dev keys proof` makes one to paste into the console ([CLI](cli.md#epicstaff-store-market-dev-keys-register)).

## `revocations.json`

| Field | Required | Meaning |
|---|---|---|
| `protocol` | yes | `1` |
| `market` | yes | The `name` of the market's `market.json`, so a list signed with a key two markets share cannot be passed off as the other market's |
| `generated_at` | yes | When it was written |
| `sequence` | yes | Grows with every publication and never goes down. EpicStaff refuses one lower than the last it accepted, or lower than the `revocations_sequence` of the index it reads with it ([Expiry and replay](#expiry-and-replay)) |
| `revocations` | no | At most 10000, each `{plugin_id, versions, reason, revoked_at, replacement_version?}`. `versions` is a list of 1–1000 versions, or `"*"` for every version; `reason` is 1–200 characters |

## Images

A plugin's `icon` and `screenshots` are media references. Their path, SHA-256 and size are in the
signed index, so whoever controls the market's host without its key cannot swap an image: a byte
changed is a different hash.

| Image | Path ends in | At most | How many |
|---|---|---|---|
| `icon` | `.png` or `.svg` | 64 KiB, as a package icon | 1 |
| `screenshots` | `.png`, `.jpg`, `.jpeg` or `.webp` | 1 MiB each | 10 |

The extension is lower case, and says what the file must be: its first bytes must be those of a
PNG, a JPEG or a WebP image. An SVG is accepted for the icon only, and must be inert, as a
package icon must: only SVG elements, no script, no event handler, no reference outside the file,
no animation and no DOCTYPE ([Manifest](manifest.md)). GIF, AVIF and SVG screenshots are refused.

A reference that breaks one of these rules (a `.gif` screenshot, a `size` over the cap, a bare
path instead of a reference, a caption on two lines) is left out by EpicStaff, and the plugin is
listed without that image: an image says nothing about what a plugin may do, so a later version
of the protocol may add a format or raise a cap without hiding the plugin from older
deployments. Only the first 10 screenshots are read; the rest are left out too. A sync does not
report a left-out image as a skipped entry. `epicstaff-store market listing`, `market check`
and signing a market file refuse such a reference, so a market built with the SDK never
publishes one.

**How EpicStaff uses them.** After a sync accepts the index, EpicStaff downloads the images it
does not hold yet, from the market, with the rules of [Fetching](#fetching): HTTPS and public
addresses only, no redirect followed, no compressed answer, no proxy. It keeps an image only
when the download is exactly `size` bytes, hashes to `sha256`, and follows the rules above; it
never decodes an image. Images are stored once by SHA-256, so an image two sources or two
plugins share is downloaded once, and one a later sync still names is not downloaded again.
Images no listing names any more are deleted.

The Store shows only those stored images, served from EpicStaff's own address. A person
browsing the Store never loads anything from the market, so the market cannot see who looks at
what, and an image cannot be used as a tracking pixel.

**Limits.** One sync downloads images for at most 120 seconds, each image for at most
20 seconds, and at most 128 MiB and 500 files; icons come first. EpicStaff stores at most 256 MiB
of images for one source. What does not fit is downloaded by the next sync.

**When an image fails.** An image that cannot be downloaded or is refused never fails the sync:
the listing is accepted, and the Store shows the plugin with a placeholder icon, or without that
screenshot. EpicStaff logs a warning with the source, the SHA-256 and the reason, and tries a
refused image again at most once a day.

## What the Store shows

The Store shows a plugin's listing to every member of the deployment's organizations, so it
shows the text a market writes as text:

- `name`, `summary`, a caption, the publisher and every other plain field is shown as plain text.
- `description`, `data_disclosure` and a version's `changelog` are Markdown, rendered with these
  rules:
  - raw HTML is shown as text, never as HTML;
  - an image in the Markdown (`![alt](url)`) is never loaded, nor made a link: its alt text is
    shown instead;
  - a link keeps its address only when it starts with `https://` or `mailto:`; any other link
    (`http:`, a relative or `//` address, `javascript:`, `data:`) is shown as its text alone;
  - a link opens in a new tab, with `rel="noopener noreferrer nofollow ugc"`;
  - a level 1 or 2 heading is shown as a level 3 heading, so market text cannot look like
    EpicStaff's own page.
- `homepage`, `support_url`, `privacy_policy_url`, `repository` and the publisher's `url` are
  https URLs ([Rules for every file](#rules-for-every-file)) and open the same way.

`stable` versions are shown, newest first; a version the market revoked is marked. `beta`
versions are shown too when a SuperAdmin turned on **Offer beta versions** for the source.

## Signatures

Every JSON file has a [minisign](https://jedisct1.github.io/minisign/) signature next to it,
pre-hashed Ed25519 like [package signatures](../explanation/trust-and-signing.md#why-minisign),
made with a key `market.json` lists: its `active` key, or, while the market rotates its key, the
`retiring` one ([Key rotation](#key-rotation)). `market.json`'s own signer must be listed in the
`market.json` it signs, in either status; a `market.json` signed with a key it does not list is
refused (`market_signature_invalid`), even when that key is pinned. The signed trusted comment
names the file, so a signature cannot be moved onto another file or another publication:

| File | Trusted comment |
|---|---|
| `market.json` | `market protocol=1` |
| `index.json` | `index sequence=<sequence> sha256=<SHA-256 of index.json>` |
| `revocations.json` | `revocations sequence=<sequence> sha256=<SHA-256 of revocations.json>` |

The sequence is written in decimal without leading zeros, and must be the file's `sequence`.
A `market.json` signed with another protocol in its trusted comment (`market protocol=2`) is
refused as `market_protocol_unsupported` once its signature verifies.

Packages are signed with the market's key the way any package is signed: the signature over
`CONTENTS.json`, with the trusted comment `plugin=<id> version=<version> contents_sha256=<hash>`
([What the signature covers](../explanation/trust-and-signing.md#what-the-signature-covers)). The
package's `sha256` and `size` in `index.json` are those of the signed file a deployment downloads.
Every package a market lists must be signed this way: EpicStaff installs a package from a market
only when it is signed with a key pinned for that market ([Downloading a
package](#downloading-a-package)).

## What EpicStaff checks

When a SuperAdmin adds a market, EpicStaff reads `market.json` and its signature and shows the
market's name, every key it lists with its status, and the key that signed it: its key id and its
**fingerprint**,
`SHA256:` followed by the unpadded base64 of the SHA-256 of the decoded public key (the 42 bytes
of `"Ed"`, the key id and the Ed25519 key). The key id is chosen at random, not derived from the
key, so only the fingerprint identifies the key; `epicstaff-store keygen`, `market init`,
`market add` and `market check` print both. Once the SuperAdmin confirms, EpicStaff pins that
key (any other key `market.json` lists is recorded as proposed, see [Key
rotation](#key-rotation)), reads `index.json` and `revocations.json` with their signatures, checks them as a sync does,
and stores their sequences with the source. Nothing is saved when one of them is refused. Those
sequences are the baseline the first sync is compared with ([Expiry and
replay](#expiry-and-replay)).

EpicStaff syncs each source in the background, again a fixed time after its last sync ended
(`PLUGINS_MARKET_SYNC_INTERVAL_MINUTES`, an hour by default), right after it is added, and when a
SuperAdmin asks ([Sync](../operator/add-a-market-source.md#sync)). Only one sync of a source runs
at a time. On every sync, EpicStaff reads the three files and their signatures, and keeps the
last good listing unless all of these hold:

- every file is within its cap; `market.json` verifies with a **pinned** key it lists, and
  `index.json` and `revocations.json` with a pinned key that `market.json` lists. A key the
  deployment pinned that `market.json` no longer lists verifies no file. A key `market.json` lists
  that the deployment has not pinned is never trusted: it is recorded as proposed for a
  SuperAdmin to confirm ([Key rotation](#key-rotation)), and a file it signs is refused with
  `market_key_unconfirmed`;
- each trusted comment names its file: kind, sequence and SHA-256;
- checking the files stays within 30 seconds of CPU time, 1 GiB of memory and 60 seconds in
  all (`market_over_limit`). EpicStaff checks them in a separate process with these limits
  before it reads them itself, so that no file, even a validly signed one, can tie it up;
- every file is of protocol 1 and follows the rules on this page, and the `market` of
  `index.json` and of `revocations.json` is `market.json`'s `name`;
- neither `sequence` is lower than the last one accepted, and `revocations.json` is not older than
  the one `index.json` names (`revocations_sequence`).

One exception: a plugin or version in `index.json` that this EpicStaff cannot read does not
refuse the sync. It is skipped and reported, and the rest of the index is accepted
([Versioning](#versioning)). `revocations.json` and `market.json` are never read in part.

When a SuperAdmin installs a plugin from the Store, or updates one installed from the source,
EpicStaff downloads its package and checks it against the listing before anyone reviews it
([Downloading a package](#downloading-a-package), [Updating an installed
plugin](#updating-an-installed-plugin)). Images are downloaded after a sync
([Images](#images)).

The [error codes](error-codes.md#plugin-market-codes) say what a refusal looks like.

## Key rotation

A market replaces its signing key in two steps, while it still holds the old key
([Rotate the market's key](../how-to/publish-a-market.md#rotate-the-markets-key)):

1. **Announce.** `market.json` lists the old key as `retiring` and the new one as `active`, and is
   signed with the old key. That signature is the endorsement: it is how a deployment that pinned
   the old key learns that the market vouches for the new one. The old key goes on signing
   `index.json`, `revocations.json` and every package; the new key signs nothing yet.
2. **Finish.** Every package is re-signed with the new key, the index (with the packages' new
   `sha256` and `size`, `sequence` raised) and `revocations.json` (same bytes, same sequence) are
   signed with it, and last `market.json` lists only the new key, signed with it. A host copies
   the files in that order: packages, `revocations.json`, `index.json`, then `market.json`.

What EpicStaff does:

- **Proposal.** At every sync whose `market.json` verifies, each key it lists that the source has
  not pinned is recorded as **proposed**, with the pinned key that signed that `market.json`. This
  happens even when the rest of the sync fails. A proposal the market no longer lists is
  withdrawn, but only by a fully accepted sync; a withdrawn key the market lists again is proposed
  again. Adding a source pins only the key the SuperAdmin compared, and records the others
  `market.json` lists as proposals at once.
- **Notice.** The source shows each proposed key with its key id, fingerprint and the key that
  endorsed it, and every active SuperAdmin with an email address gets one email per sync that
  finds new proposals (`EpicStaff: the plugin market <name> proposes a new signing key`), through
  an SMTP relay only. Each proposed key is emailed once: a withdrawn key that comes back is not
  emailed again, while a retired key the market lists again is a new proposal and is.
- **Confirmation.** A SuperAdmin confirms a key by its full public key; it is then pinned next to
  the old one, and a sync is queued; if a sync is running, one more runs once it ends, so the new
  key is used without waiting for the schedule. A key the source no longer proposes is refused with
  `market_key_changed`, and so is one that would take the source past 32 pinned keys.
- **Refusal until confirmed.** A proposed key is never trusted. While the market signs with the
  old key nothing changes; once it signs with the new key, a source that has not confirmed it
  keeps its last good listing and records `market_key_unconfirmed`, naming the key and its
  fingerprint.
- **Retirement.** On a source that confirmed the new key, the first fully accepted sync whose
  `market.json` no longer lists the old key, and is signed by a key pinned after it, retires the
  old key. EpicStaff keeps it, marked retired, and never trusts it again: no file or package it
  signs is accepted from that market, and a file it signs is refused with
  `market_signature_invalid`, naming when it was retired, as a host serving an outdated file
  (`<file> is signed with key <key id>, which this source retired on <YYYY-MM-DD HH:MM UTC>; the host is serving an outdated <file>. The last good listing is kept.`). A retired key the market lists again is a new proposal, to be confirmed again. An
  older key never retires a newer one, so a host serving an earlier `market.json` cannot strip a
  confirmed key. Retired and withdrawn keys are not shown on the source.
- **Updates.** The first update of each plugin after the rotation has another signer than the
  installed version: it waits for a SuperAdmin's review, also on a source that updates
  automatically.

**A lost or compromised key has no rotation.** Nothing can endorse a new key without the old one.
The market publishes again with a new key and tells operators through its own channel; each
deployment's sync then fails with `market_signature_invalid`, whose message adds `If the market
replaced its key and you never saw a 'New key' notice, ask its operator for the new fingerprint;
you will have to remove and re-add the source.` (only for a signer the source never pinned, never
had proposed and never retired). Each deployment removes the source and adds it again, comparing
the new fingerprint. That resets the
source's replay baseline ([A market's first listing is taken as
served](../explanation/accepted-risks.md#a-markets-first-listing-is-taken-as-served)), and the
plugins installed from the old source can no longer be updated from the market. Since whoever
holds the old key can also announce a key of their own, a SuperAdmin confirms only a fingerprint
the market's operator gave them through another channel.

## Versioning

This page is version 1 of the protocol. A market keeps `protocol` at `1` as long as an older
EpicStaff can still read it: new optional fields are ignored.

A file of another protocol (its `protocol` another whole number, or `market.json` signed with
`market protocol=<n>`) is refused before any other rule is checked, since those of another
protocol are not this one's: `market_protocol_unsupported`, with a message such as `index.json
uses market protocol 2; this reader supports protocol 1 only.` EpicStaff adds that it must be
updated to read the market. A sync keeps the last good listing; adding the source saves nothing.
`epicstaff-store market check` reports it as the problem `index.protocol: is 2; this reader
supports protocol 1 only`. On a sync and when a source is added, a file whose signature does not
verify with a pinned key is refused for that first, so only the market's key holder can make
EpicStaff report another protocol. Checking a market before adding it trusts no key yet, and
reads every rule of `market.json`, its `protocol` included, before the signature.

A plugin or version in `index.json` may be made for a newer EpicStaff: it names a newer contract
in `platform` (`"hook_api": 2`), or a field this EpicStaff's manifest does not have, in an `access`
item for example. EpicStaff does not read such an entry in part, since ignoring a field it does
not know could show a SuperAdmin less than the plugin asks for. It skips the entry and reports
it, with the problems found:

- a version that breaks a rule is skipped, and the plugin is listed with its other versions;
- a plugin whose own fields break a rule, or none of whose versions can be read, is skipped with
  every version;
- an `icon` or `screenshots` reference this EpicStaff cannot use is left out alone, and the plugin
  is listed without it ([Images](#images)): images are the one part of an entry read in part,
  since leaving one out hides nothing the plugin asks for;
- an entry that is not an object is skipped.

So one market can list plugins for several versions of EpicStaff, and each deployment lists what
it can read. These still refuse the whole index: a top-level field that breaks a rule,
`plugins` that is not a list, a plugin `id` listed twice, or a version listed twice in one plugin.
A skipped entry's string `id` and SemVer versions count for those checks.

An index with more than 1000 entries this EpicStaff cannot read is refused too, as soon as the
1001st is found, with the problem `more than 1000 entries cannot be read by this EpicStaff; the
index is refused` and the problems of the first entry left out. Each plugin and each version
counts, a version as soon as it is read, even when its plugin is then left out whole. Reading on
would cost a validation per entry, and a market whose entries are mostly for a newer EpicStaff
is better not shown at all. The deployment keeps its last good listing, as for any refused file.

`market.json` and `revocations.json` are read whole or refused. A revocation that breaks a rule
refuses the whole list: skipping it would hide that a version was pulled back.

What EpicStaff reports stays short however much is wrong: the first 50 skipped entries, each
with its first 10 problems, and how many entries were skipped in all; for a refused file, its
first 50 problems. The rest is counted in a last problem, `and <n> more`. An entry that breaks
more than 1000 rules is reported as `breaks <n> rules, too many to list`.

`epicstaff-store market add`, `market listing` and `market check` are stricter than EpicStaff: an
entry or an image reference the SDK they run with cannot read is a problem. Check a market with an SDK that knows every entry you publish;
deployments on an older EpicStaff skip what they cannot read.

### Expiry and replay

- **Sequence.** A sync refuses an `index.json` or a `revocations.json` whose `sequence` is lower
  than the last one it accepted from the source (`market_rolled_back`), and keeps the last good
  listing. The same sequence again is accepted: it is the same publication served again. This
  stops an old, validly signed copy from bringing back a version the market withdrew.
- **The revocations an index names.** A sync also refuses a `revocations.json` whose `sequence`
  is lower than the `revocations_sequence` of the `index.json` it reads with it
  (`market_rolled_back`), and keeps the last good listing. Without this rule, whoever controls the
  market's host, without its signing key, could serve the current index next to an older list for
  as long as they liked, and a version the market revoked since would stay installable. A
  `revocations.json` newer than the index names is accepted: a market publishes the list before
  the index that names it.
- **The first baseline.** The sequences a sync is compared with are taken when the source is
  added: EpicStaff reads and checks `index.json` and `revocations.json` then and stores their
  sequences ([What EpicStaff checks](#what-epicstaff-checks)). What remains trusted on first use
  is what the host serves at the moment the SuperAdmin adds the source. Removing a source and
  adding it again takes a new baseline the same way, so it too accepts whatever the host serves
  at that moment ([Accepted risks](../explanation/accepted-risks.md#a-markets-first-listing-is-taken-as-served)).
- **Revocations.** The entries of the last accepted `revocations.json` are kept with the source.
  A version they revoke, by version or with `"*"`, cannot be installed from the Store, and a
  package of it that waits for review cannot be approved (`market_release_revoked`). A plugin
  that already runs a revoked version is warned about ([What EpicStaff does with
  revocations](#what-epicstaff-does-with-revocations)).
- **Expiry.** An index past its `expires_at` is still accepted and its plugins stay listed, but
  nothing is installed from the source until a sync accepts a fresh index
  (`market_index_expired`). The source is shown as stale, and every active SuperAdmin with an
  email address is emailed once for that expiry, through the deployment's SMTP relay; without a
  relay, nothing is sent ([Old, expired and revoked
  listings](../operator/add-a-market-source.md#old-expired-and-revoked-listings)).

These rules leave one thing a host can do without the key: keep serving the publication a
deployment last accepted, so that it does not learn of a newer one. The index's expiry bounds
that: once it passes, nothing is installed from the source until a fresh index arrives, and the
SuperAdmins are told. Since a deployment syncs on a schedule, `expires_at` should be many times
its sync interval, so that a market that publishes on time is never seen stale. The default of
`epicstaff-store market add`, `market listing` and `market revoke`, 30 days, is.

## Fetching

EpicStaff fetches the files over HTTPS only, from addresses on the public internet: an address
that resolves to a loopback, private, link-local, shared or reserved address is refused when it
connects. Plain HTTP and private addresses are accepted only in [plugin development
mode](../how-to/local-development.md), and private addresses also for a source marked as on the
internal network, which may trust its own CA as well ([A market on your internal
network](../operator/add-a-market-source.md#a-market-on-your-internal-network)). It uses no proxy
from its environment.

The answer for each file must be `200` with the file as it is:

- a redirect is refused and reported with its target, so the SuperAdmin can add the final
  address instead; EpicStaff follows none;
- a compressed answer (a `Content-Encoding` other than `identity`) is refused: EpicStaff asks for
  the file uncompressed, and checks sizes and signatures on the bytes as served;
- a file over its cap is refused, by its `Content-Length` or as soon as it passes the cap while
  it streams;
- a `401` or `403` is `market_access_denied` ([Private markets](#private-markets)); any other
  answer than `200` is `market_unreachable`.

Each step has a time limit, and no step gets more than what is left of the file's and the
operation's time:

| Stage | Limit |
|---|---|
| Looking up the host's addresses | 5 seconds |
| Each connection attempt, one per address the host resolves to | 5 seconds |
| The TLS handshake | 5 seconds in all |
| Each write, and each read (headers, `1xx` answers, the body) | 10 seconds each |
| One file, from looking up the host to its last byte | 20 seconds in all |
| One operation: checking a market before adding it reads 2 files; adding it, and a sync, 6 | 45 seconds in all; each file gets 20 seconds or what is left, whichever is less |
| Downloading one package, when a plugin is installed from the Store | 240 seconds in all, from looking up the host to the last byte; the steps above keep their own limits |

A limit passed is `market_unreachable`, with one of these messages:

- `<url> took longer than 20 seconds to download.`
- `Reading the market took longer than 45 seconds in all; EpicStaff stopped at <url>.`
- `<url> did not answer in time (<reason>).`

### Private markets

A source can hold a read token, which a SuperAdmin enters when adding the source or later. On every
request under the source's address (the six files, packages and images alike) EpicStaff then sends
`Authorization: Bearer <token>`, whatever `market.json`'s `access` says:

- only to URLs under the source's address: same scheme, host and port, and the source's path as
  their prefix once `.` and `..` segments are resolved, with no `%` after that prefix. Every URL
  EpicStaff fetches is built from that address, so the token goes nowhere else; one that would
  leave it is refused before anything is sent;
- never through a redirect, since EpicStaff follows none;
- in each request, never as a default of the connection.

A read token is 16 to 1024 characters of letters, digits and `-._~+/`, optionally ending in `=`
(the bearer token form of RFC 6750); surrounding spaces are trimmed. A private market:

- **must** ask for the token for `market.json`, `index.json`, `revocations.json`, their
  `.minisig` files and every package;
- **may** serve images without it. `epicstaff-store market listing` names each image by its
  SHA-256 (`packages/<id>/media/<sha256>.<extension>`), so nobody finds one without the index.
  EpicStaff serves its own copies of the images by hash, without signing in, as for a public
  market ([Store images are reachable by their
  hash](../explanation/accepted-risks.md#store-images-are-reachable-by-their-hash));
- answers a request without a valid token with `401` (or `403`), not `404`. `401` is clearer:
  some hosts also answer `403` for a file they do not have, so EpicStaff's message for a `403`
  without a token names both causes.

A `401` or `403` is `market_access_denied`:

- `401` without a token: `<url> answered HTTP 401: this market is private and needs a read token.`
- `403` without a token: `<url> answered HTTP 403: this market is private and needs a read token, or the host does not serve this file (some hosts answer 403 for a missing file).`
- with a token: `<url> answered HTTP 401: the market refused EpicStaff's read token; replace it.`
  (`403` in place of `401` when the host answered that).

 A stored token EpicStaff can no longer
decrypt is `market_access_denied` too: `EpicStaff can no longer decrypt this source's read token
(the secrets key changed); enter it again.` A host answering `404` is `market_unreachable`. In
plugin development mode, a plain `http://` market receives the token in clear.

### Downloading a package

A SuperAdmin installs a plugin from the Store by its source, its `id` and a version. EpicStaff
resolves that version in the source's listing as the last good sync stored it, not by reading
`index.json` again, and from then on checks the download against that entry, so a sync running
meanwhile cannot change what the package is checked against:

- the plugin must be listed (`listed` is not `false`), or already installed from this source,
  with at least one version on a channel the source offers (`stable`, and `beta` when a SuperAdmin
  turned on **Offer beta versions**), or the install is refused with `market_listing_not_found`;
- the version must be one of those versions, build metadata aside, or the install is refused with
  `market_listing_changed`: the listing changed since the Store was loaded.

The package's `path` is joined to the market address. The [path rules](#rules-for-every-file)
keep the result under that address, and the download follows the same rules as every other file:
HTTPS and public addresses only, `200` with the file as it is, no redirect followed (a package
that moved is refused, naming the target), no compressed answer, no proxy. A download that breaks
one of these rules or passes its time limit is `market_unreachable`.

EpicStaff then checks the following, and stores nothing unless every check passes:

1. **Size.** A `size` larger than the deployment's `PLUGINS_MAX_PACKAGE_MB` is refused with
   `package_too_large` before any request. The download may not exceed `size`: a larger
   `Content-Length` is refused before the body, and the download stops as soon as it streams
   past `size`. Once complete, the package must be exactly `size` bytes. Otherwise
   `market_package_mismatch`.
2. **SHA-256.** The downloaded bytes must hash to `sha256`, or `market_package_mismatch`.
3. **The package.** The package goes through every check of an upload. Its manifest's `id` and
   `version` must be the listing's `id` and the version entry's `version`, or
   `market_package_mismatch` naming the field.
4. **The signature.** The package must be signed with a key pinned for this source, and
   verify. An unsigned package, or one signed with any other key, is refused with
   `market_package_untrusted`, even when the key is one the deployment trusts for uploads
   (`PLUGINS_TRUSTED_SIGNING_KEYS`). A signature with a pinned key that does not verify is
   `invalid_signature`.

A package that passes waits for a SuperAdmin's review as an uploaded one does, shown as Trusted
through the source's key. Approving it checks the signature again with the keys the source pins
at that moment. See [Trust and signing](../explanation/trust-and-signing.md#markets).

## Updating an installed plugin

A plugin installed from a source is bound to that source, and is updated from it only:

- EpicStaff offers an update when the plugin is installed (not uninstalled or being deleted), its
  source still exists, and the source's listing has a version, on a channel the source offers,
  that the market has neither revoked nor deprecated and that is newer in SemVer order (build
  metadata aside) than the installed version, or than the version an upgrade in progress moves
  to. The newest such version is offered. A plugin listed with `listed: false` still gets updates;
  one the index no longer holds gets none. Another source's
  listing of the same `id` is never read, so it can never offer an update, however high its
  version.
- The update is downloaded and checked like a first install ([Downloading a
  package](#downloading-a-package)): the package must be signed with a key pinned for the bound
  source, and only those keys count. A version that is not newer than the installed one is
  refused with `plugin_version_not_newer` before anything is downloaded; one from another
  source, with `plugin_identifier_taken`.
- An index past its `expires_at` still shows the update, marked as expired, and installing it is
  refused with `market_index_expired` until a sync accepts a fresh index.
- The update then goes through the review of any new version, which shows what the plugin asks
  for beyond the installed version, and approving it checks again that the package comes from the
  bound source, with the keys and revocations the source has at that moment.

A plugin may be listed in several markets under the same `id`. A deployment lists each source's
listing on its own, installs the plugin from one of them, and from then on takes its updates from
that one only: on the others, installing is refused and the Store says where the plugin is
installed from ([The same plugin in two
sources](../operator/add-a-market-source.md#the-same-plugin-in-two-sources)). Publish every version
in each market you list the plugin in, so that each deployment can update it from the market it
chose.

A package uploaded by hand never updates a plugin bound to a source (`plugin_bound_to_market`).
A plugin whose source was removed is updated no more: adding a source with the same address
again does not bind the plugin to it, since whoever holds that address later could then publish
its updates.

A SuperAdmin can let a source update its plugins by itself ([Update
policy](../operator/add-a-market-source.md#update-policy)). After each sync it accepts, such a
source installs the version it offers, through the same download, checks and approval, when that
version asks for nothing the installed version did not: no new access, outbound hosts, public
paths, user permissions, settings, database, backend or signer, and no new database migrations or
`upgrade` hook. It must also change nothing EpicStaff shows about the plugin in its own pages:
the app menu, the name, description and publisher, the icons (compared by content), and the
texts of its permissions, settings, access and outbound hosts. Any other version waits for a SuperAdmin's review, as on a source that updates by
hand. A market cannot choose this: the policy is the deployment's.

## What EpicStaff does with revocations

After each sync of a source it accepts, EpicStaff compares the source's revocations with every
plugin bound to that source ([Updating an installed plugin](#updating-an-installed-plugin)).
When the version a plugin runs is revoked (build metadata aside, by version or with `"*"`), it
copies the revocation onto the plugin: the reason, `revoked_at`, `replacement_version`, and the
market's name and address. The first entry that revokes the version is the one used. Only the
bound source counts: a plugin installed from an upload, or from another market, is never warned
about, whatever another market revokes.

- **It warns, and never stops the plugin.** The plugin keeps running in every organization, with
  its grants, keys and access, until a SuperAdmin acts. The plugins list marks it **Revoked by**
  the market, with the reason, and the plugin's page shows a warning with the reason, when the
  version was revoked and the replacement, next to the actions a SuperAdmin can take: review the
  update the source offers, suspend the plugin in organizations, or uninstall it. EpicStaff shows
  the reason and the market's name as plain text, never as markup.
- **The replacement.** When `replacement_version` is newer than the installed version, the
  source offers an update as for any newer version; a revoked version is never offered. When it
  is older, the warning says that the market recommends it and that EpicStaff does not
  downgrade.
- **It follows the running version.** The warning applies to the version the plugin runs now.
  Once an upgrade to another version completes, the warning goes away at once, without a sync;
  while the upgrade runs, or after it is cancelled, it stays. When a later `revocations.json` no
  longer revokes the version, the warning goes away at the sync that accepts it.
- **It survives the source's removal.** The revocation is stored with the plugin, so removing
  the source keeps the warning and the market's name; the warning then says the source was
  removed, so the plugin cannot be updated.
- **One email for each revocation.** All the revocations one sync of a source finds go out in
  one email to every active SuperAdmin who has an email address, each in a message of their own.
  It names, for each plugin, its name and identifier, the installed version, the market, the
  reason, when it was revoked and the replacement, with a link to the plugin's page. A
  revocation is emailed once; one the market publishes again with a new `revoked_at` is emailed
  again. The email goes out only through a real SMTP relay (`DJANGO_EMAIL_HOST`); without one,
  EpicStaff sends nothing and logs a warning without addresses, and the next sync it accepts
  after a relay is set sends it. When no message could be delivered, the next accepted sync tries
  again.
