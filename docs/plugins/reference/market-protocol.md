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
└── packages/<plugin id>/<version>.esplugin
```

The market address is an `https://` URL without user name, password, query or fragment, at most
2048 characters. EpicStaff reads the three JSON files and their signatures from that address
with these fixed names; every other path (packages, icons, screenshots) comes from `index.json`
and is relative to the address.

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

- `protocol` is `1`. EpicStaff refuses a file with any other `protocol`.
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
| `access` | no | `public` (default) or `token`: reading the market needs a bearer token it issues. This version of EpicStaff reads public markets only |
| `signing_keys` | yes | 1–8 keys, each `{key_id, public_key, status}`, key ids distinct, at least one `active` |

A signing key:

| Field | Meaning |
|---|---|
| `key_id` | 16 upper-case hexadecimal digits, as minisign shows the key's id. Must be `public_key`'s id |
| `public_key` | The minisign public key in its one-line form, `RW` and 54 more characters |
| `status` | `active`: signs the market's files and packages. `retiring`: still listed while it is replaced |

## `index.json`

| Field | Required | Meaning |
|---|---|---|
| `protocol` | yes | `1` |
| `market` | yes | The `name` of the market's `market.json` |
| `generated_at` | yes | When this index was written |
| `expires_at` | yes | Until when it may be used; after `generated_at`. A market publishes again before then. Past it, EpicStaff still lists the plugins but installs none from the source ([Expiry and replay](#expiry-and-replay)) |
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
| `icon`, `screenshots` | no | Paths to image files; at most 10 screenshots |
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
| `source` | no | `{repository, commit, tag?, tag_signed_by?}`: the https repository and the commit (40 or 64 lower-case hexadecimal digits) it was built from |
| `platform` | yes | Copied from the manifest |
| `access`, `user_permissions`, `outbound_hosts`, `database` | `user_permissions` yes | Copied from the manifest, so EpicStaff can show what the plugin asks for before anyone downloads it. At most 100 `access` declarations, 6 `user_permissions` (one per action, as in the manifest) and 100 `outbound_hosts` (the manifest's own cap) |
| `changelog` | no | Markdown, at most 20000 characters |
| `deprecated` | no | `{message}`: why it should no longer be installed |
| `review` | no | `{mode: automatic or human, reviewed_at}` |
| `checks` | no | `{passed}`: the outcome of the market's automatic checks |

The latest version of a plugin on a channel is its highest version in SemVer order, with
[the same precedence](compatibility-and-versioning.md) EpicStaff uses for uploads.

## `revocations.json`

| Field | Required | Meaning |
|---|---|---|
| `protocol` | yes | `1` |
| `market` | yes | The `name` of the market's `market.json`, so a list signed with a key two markets share cannot be passed off as the other market's |
| `generated_at` | yes | When it was written |
| `sequence` | yes | Grows with every publication and never goes down. EpicStaff refuses one lower than the last it accepted, or lower than the `revocations_sequence` of the index it reads with it ([Expiry and replay](#expiry-and-replay)) |
| `revocations` | no | At most 10000, each `{plugin_id, versions, reason, revoked_at, replacement_version?}`. `versions` is a list of 1–1000 versions, or `"*"` for every version; `reason` is 1–200 characters |

## Signatures

Every JSON file has a [minisign](https://jedisct1.github.io/minisign/) signature next to it,
pre-hashed Ed25519 like [package signatures](../explanation/trust-and-signing.md#why-minisign),
made with an `active` key of `market.json`. The signed trusted comment names the file, so a
signature cannot be moved onto another file or another publication:

| File | Trusted comment |
|---|---|
| `market.json` | `market protocol=1` |
| `index.json` | `index sequence=<sequence> sha256=<SHA-256 of index.json>` |
| `revocations.json` | `revocations sequence=<sequence> sha256=<SHA-256 of revocations.json>` |

The sequence is written in decimal without leading zeros, and must be the file's `sequence`.

Packages are signed with the market's key the way any package is signed: the signature over
`CONTENTS.json`, with the trusted comment `plugin=<id> version=<version> contents_sha256=<hash>`
([What the signature covers](../explanation/trust-and-signing.md#what-the-signature-covers)). The
package's `sha256` and `size` in `index.json` are those of the signed file a deployment downloads.
Every package a market lists must be signed this way: EpicStaff installs a package from a market
only when it is signed with a key pinned for that market ([Downloading a
package](#downloading-a-package)).

## What EpicStaff checks

When a SuperAdmin adds a market, EpicStaff reads `market.json` and its signature and shows the
market's name with the key that signed it: its key id and its **fingerprint**,
`SHA256:` followed by the unpadded base64 of the SHA-256 of the decoded public key (the 42 bytes
of `"Ed"`, the key id and the Ed25519 key). The key id is chosen at random, not derived from the
key, so only the fingerprint identifies the key; `epicstaff-plugin keygen`, `market init`,
`market add` and `market check` print both. Once the SuperAdmin confirms, EpicStaff pins that
key, reads `index.json` and `revocations.json` with their signatures, checks them as a sync does,
and stores their sequences with the source. Nothing is saved when one of them is refused. Those
sequences are the baseline the first sync is compared with ([Expiry and
replay](#expiry-and-replay)).

On every sync, EpicStaff reads the three files and their signatures, and keeps the last good
listing unless all of these hold:

- every file is within its cap and verifies with a **pinned** key; a key `market.json` lists but
  the deployment has not pinned is ignored;
- each trusted comment names its file: kind, sequence and SHA-256;
- every file follows the rules on this page, and the `market` of `index.json` and of
  `revocations.json` is `market.json`'s `name`;
- neither `sequence` is lower than the last one accepted, and `revocations.json` is not older than
  the one `index.json` names (`revocations_sequence`).

One exception: a plugin or version in `index.json` that this EpicStaff cannot read does not
refuse the sync. It is skipped and reported, and the rest of the index is accepted
([Versioning](#versioning)). `revocations.json` and `market.json` are never read in part.

When a SuperAdmin installs a plugin from the Store, EpicStaff downloads its package and checks it
against the listing before anyone reviews it ([Downloading a package](#downloading-a-package)).

The [error codes](error-codes.md#plugin-market-codes) say what a refusal looks like.

## Versioning

This page is version 1 of the protocol. A market keeps `protocol` at `1` as long as an older
EpicStaff can still read it: new optional fields are ignored.

A plugin or version in `index.json` may be made for a newer EpicStaff: it names a newer contract
in `platform` (`"hook_api": 2`), or a field this EpicStaff's manifest does not have, in an `access`
item for example. EpicStaff does not read such an entry in part, since ignoring a field it does
not know could show a SuperAdmin less than the plugin asks for. It skips the entry and reports
it, with the problems found:

- a version that breaks a rule is skipped, and the plugin is listed with its other versions;
- a plugin whose own fields break a rule, or none of whose versions can be read, is skipped with
  every version;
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

`epicstaff-plugin market add` and `market check` are stricter than EpicStaff: an entry the SDK they
run with cannot read is a problem. Check a market with an SDK that knows every entry you publish;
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
  package of it that waits for review cannot be approved (`market_release_revoked`).
- **Expiry.** An index past its `expires_at` is still accepted and its plugins stay listed, but
  nothing is installed from the source until a sync accepts a fresh index
  (`market_index_expired`).

These rules leave one thing a host can do without the key: keep serving the publication a
deployment last accepted, so that it does not learn of a newer one. The index's expiry bounds
that: once it passes, nothing is installed from the source until a fresh index arrives.

Not yet: a revoked release that is already installed is not marked, and an expired source is not
marked stale or announced to the SuperAdmins. A later version of EpicStaff is planned to do both.

## Fetching

EpicStaff fetches the files over HTTPS only, from addresses on the public internet: an address
that resolves to a loopback, private, link-local, shared or reserved address is refused when it
connects. Plain HTTP and private addresses are accepted only in [plugin development
mode](../how-to/local-development.md). It uses no proxy from its environment.

The answer for each file must be `200` with the file as it is:

- a redirect is refused and reported with its target, so the SuperAdmin can add the final
  address instead; EpicStaff follows none;
- a compressed answer (a `Content-Encoding` other than `identity`) is refused: EpicStaff asks for
  the file uncompressed, and checks sizes and signatures on the bytes as served;
- a file over its cap is refused, by its `Content-Length` or as soon as it passes the cap while
  it streams.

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

### Downloading a package

A SuperAdmin installs a plugin from the Store by its source, its `id` and a version. EpicStaff
resolves that version in the source's listing as the last good sync stored it, not by reading
`index.json` again, and from then on checks the download against that entry, so a sync running
meanwhile cannot change what the package is checked against:

- the plugin must be listed (`listed` is not `false`) with at least one `stable` version, or the
  install is refused with `market_listing_not_found`;
- the version must be one of its `stable` versions, build metadata aside, or the install is
  refused with `market_listing_changed`: the listing changed since the Store was loaded.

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
