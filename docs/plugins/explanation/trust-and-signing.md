# Trust and signing

Every plugin package installs as either **Trusted** or **Untrusted**. This page explains what
decides it, what it does and does not protect, and why packages are signed the way they are.

## Trusted is a label, not a permission

A Trusted plugin and an Untrusted plugin can do exactly the same things once approved. The label
answers one question for the SuperAdmin reviewing a package: *did someone this deployment trusts
publish exactly these files?*

- **Trusted:** the package is signed with a key listed in the deployment's
  `PLUGINS_TRUSTED_SIGNING_KEYS`, and the signature verifies. The review shows the key's name,
  and the publisher shown in the manifest is backed by that key. A package installed from a
  market source is judged by that source's pinned keys instead ([Markets](#markets)).
- **Untrusted:** the package is unsigned, or signed with a key the deployment does not list. It
  can still be installed, but the review shows a warning, the publisher is shown as *claimed*,
  and approving needs an explicit acknowledgement that the package runs unverified code.

Neither label checks what the code does. Installing a plugin means trusting its code; the
protection is that only a SuperAdmin installs plugins, after reading what each package asks for.

## What EpicStaff decides from a signature

| The package | Result |
|---|---|
| has no `CONTENTS.json.minisig` | Untrusted, signature *absent* |
| is signed with a key the deployment does not list | Untrusted, signature *unknown key*; the review shows the key id, so the SuperAdmin can ask the publisher about it. The trusted comment must still name this package, or the upload is refused |
| is signed with a listed key, both signatures verify and the trusted comment names this package | Trusted, signature *valid*, with the key's name |
| is signed with a listed key and any of these checks fails | Refused: `invalid_signature` |
| has a signature file that is not a minisign signature | Refused: `invalid_plugin`, at `signature` |

An Untrusted result is never a reason to refuse an upload; a signature that is present but wrong
always is. A broken signature on a package means someone changed it after signing, and EpicStaff
does not guess which part to believe.

The decision is made twice: at upload, for the review, and again when the SuperAdmin approves,
with the keys listed at that moment. A package signed with a key the operator has removed since
the upload is Untrusted at approval and needs the acknowledgement; one signed with a key listed
since then is Trusted. The review shows the newer result.

## What the signature covers

The signature is over `CONTENTS.json` only, and `CONTENTS.json` lists every other file of the
package with its size and SHA-256. EpicStaff checks each file against that list before it looks
at the signature, so one signature covers the whole package: change one byte of any file and
either the list no longer matches or the signature no longer verifies.

The signature's *trusted comment* is itself signed, and must read exactly

```
plugin=<id> version=<version> contents_sha256=<SHA-256 of CONTENTS.json>
```

so a valid signature cannot be moved onto another plugin, another version of the same plugin, or
another `CONTENTS.json`. EpicStaff checks the comment even for keys it does not list.

## Why minisign

The format is [minisign](https://jedisct1.github.io/minisign/)'s: Ed25519 signatures over a
BLAKE2b-512 hash of the file, with a signed trusted comment.

- **It works offline.** Verifying needs only the public keys the operator listed. A deployment
  installs plugins without reaching any outside service, and keyless schemes that depend on an
  online log or certificate authority could not offer that.
- **Keys are small text.** A public key is one line (`RW…`), easy to publish next to a plugin's
  sources and to paste into `PLUGINS_TRUSTED_SIGNING_KEYS`.
- **Two tools work.** `epicstaff-store keygen`, `sign` and `verify` write and read the same
  files as the reference `minisign` tool, so a publisher can keep a password-protected key and
  sign with `minisign`, and anyone can check a signature without EpicStaff's tools.

Only pre-hashed signatures (the default of minisign 0.10 and later) are accepted.

## Keys

- **One key per publisher**, not per plugin. Operators decide whom they trust, not which plugin.
- **Keep the secret key off build servers you do not control.** Anyone holding it can publish
  packages every deployment that lists your key shows as Trusted.
- **A key id is 16 hexadecimal digits** (`41B1052724E3F245`), shown as minisign shows it. The
  review shows it for every signed package, so a SuperAdmin can compare it with the id your
  public key file names.
- **A key id is not a fingerprint.** minisign picks the key id at random when it makes a key; it
  is not derived from the key, so anyone can make another key with the same id. What identifies a
  key is its **fingerprint**: `SHA256:` and the unpadded base64 of the SHA-256 of the whole public
  key (`SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0`). EpicStaff and `epicstaff-store`
  always show the two side by side; when someone has to recognize your key, give them both and
  ask them to compare the fingerprint.
- **Rotating a key:** create a new one, ask operators to add it next to the old one, sign new
  packages with it, then ask them to remove the old one. Packages already approved stay
  installed; the label matters at review time. A market's key rotates differently, through the
  market itself ([Markets](#markets)).
- **A leaked key:** ask operators to remove it from `PLUGINS_TRUSTED_SIGNING_KEYS` at once. From
  then on, packages signed with it install as Untrusted, including uploads still waiting for
  approval.

## Markets

A [market](../reference/market-protocol.md) signs with a key of its own. Its `market.json`,
`index.json` and `revocations.json` each carry a minisign signature whose trusted comment names
the file (and, for the index and the revocations, their sequence and SHA-256), and every package
it publishes is re-signed with the market's key, with the same trusted comment as any package
signature.

Trust in a market is decided once, when a SuperAdmin adds it. EpicStaff shows the key that signed
the market's `market.json`, with its key id and fingerprint, and the SuperAdmin compares them
with what the market's operator published through a channel they trust. Confirming pins that key
for the source. From then on, a sync is accepted only when every file verifies with a pinned key
that the market's `market.json` lists, and `market.json`'s signer must be listed in the file it
signs. Showing a market's own key before it is pinned proves only that the market is consistent
with itself, not who runs it: that is why the fingerprint check is the SuperAdmin's.

A market replaces its key by [rotation](../reference/market-protocol.md#key-rotation): its old key
signs a `market.json` that announces the new one, and keeps signing until the market finishes the
rotation. EpicStaff records the new key as proposed and never trusts it by itself: a SuperAdmin
confirms it, comparing its fingerprint with what the market's operator gave them through another
channel, exactly as for the first key. The old key's endorsement proves only that whoever holds
the old key wants the new one; if the old key leaked, that may not be the market. Once a sync
accepts the market signed with the new key, the old key is retired: kept, and never trusted for
that market again. A market whose key is lost
or compromised cannot rotate: the deployment removes the source and adds it again ([A new key for
a market](../operator/add-a-market-source.md#a-new-key-for-a-market)).

### Packages installed from a market

Trust in a market package is decided per package, by where it came from, never for the whole
deployment:

- **A package installed from the Store** is judged with the keys pinned for its source, and
  only those. Signed with one of them and verifying, it is Trusted, shown with the source's name.
  Unsigned, or signed with any other key, it is refused before review
  (`market_package_untrusted`) rather than offered as Untrusted: a market signs every package it
  lists, and a plugin installed from a source that no key vouches for would be bound to that
  source for nothing. A key listed in `PLUGINS_TRUSTED_SIGNING_KEYS` does not count here, and
  neither does another market's key, so one market cannot make another market's listing Trusted.
- **A package uploaded by hand** is judged with `PLUGINS_TRUSTED_SIGNING_KEYS` only. A package
  signed with a market's key is Untrusted when uploaded, signature *unknown key*, unless that key
  is also listed there. Pinning a market's key never adds it to that setting.

As for uploads, the decision is made again when the SuperAdmin approves, with the keys the
source pins at that moment: a package whose key the source no longer pins is refused
(`market_package_untrusted`), and one whose source was removed since the download cannot be
approved (`market_source_removed`); reject it. Before anything is judged, the downloaded
package must have exactly the size and SHA-256 the source's index lists, and its manifest the
listing's plugin id and version ([Downloading a
package](../reference/market-protocol.md#downloading-a-package)).

An approved plugin remembers the source it was installed from, and is updated from that source
only: an update is judged with the keys that source pins, like the first install, and a package
uploaded by hand is refused (`plugin_bound_to_market`). Removing the source later does not change
the plugin: it keeps running, still shows the source's address, and gets no more updates. Adding
a source with the same address again does not bind it again, since the key behind an address can
change hands ([Update a plugin from its
source](../operator/add-a-market-source.md#update-a-plugin-from-its-source)).

## The trusted keys setting

For operators, `PLUGINS_TRUSTED_SIGNING_KEYS` is a comma-separated list of `<name>:<public key>`
entries (`none` lists no key). A name is 1–64 letters, digits, `.`, `_` or `-`, starting with a letter or digit; names and keys
must not repeat. EpicStaff refuses to start with a malformed list (start-up check
`plugins.E004`, see [Enable the plugin platform](../operator/enable-plugins.md)).
