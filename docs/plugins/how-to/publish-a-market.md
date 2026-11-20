# Publish a market

A market lists plugins for EpicStaff deployments to find and install. It is a folder of signed
static files: you build it on your machine with `epicstaff-plugin market`, copy it to any HTTPS
host that serves files as they are, and give operators its address and your key's fingerprint.
This guide builds one; the format is in the [market protocol](../reference/market-protocol.md).

Each package you publish is copied into the market re-signed with the market's key, so
deployments that pinned your market see every package from it as signed by that key. Publish only
packages you are willing to vouch for.

## 1. Create the market's key

A market has a signing key of its own. Keep it apart from the keys plugin authors sign their
packages with:

```bash
epicstaff-plugin keygen --out ~/keys/acme-market
```

```
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
secret key: /home/you/keys/acme-market.key (unencrypted; keep it private)
public key: /home/you/keys/acme-market.pub
PLUGINS_TRUSTED_SIGNING_KEYS entry: acme-market:RWRF8uMkJwWxQWjHvGCM65zBNxFclRsPWqGCgGZJfcTC4RCg+93o19KJ
```

Note the key id and the fingerprint: operators compare them with what EpicStaff shows when they
add your market. The last line is for trusting the key on direct uploads; a market does not need
it. Anyone holding the secret key can publish in your market's name, so keep it off machines you
do not control ([Keys](../explanation/trust-and-signing.md#keys)).

## 2. Create the market folder

```bash
epicstaff-plugin market init acme-market --key ~/keys/acme-market.key --name "Acme plugins" --homepage https://plugins.acme.example --contact plugins@acme.example
```

```
initialised market 'Acme plugins' in acme-market
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
```

It writes `market.json` naming your key as the active signing key, an empty `revocations.json`
and an empty `index.json` that names it (`revocations_sequence`), each with its signature. The
empty index is valid for 30 days.

## 3. Add a package

Build and check the package as for a direct upload ([Sign and package a
plugin](sign-and-package.md)); signing it yourself is optional, since the market signs its copy.
Then add it:

```bash
epicstaff-plugin market add acme-market weather-0.7.0.esplugin --key ~/keys/acme-market.key --summary "Forecasts for the places your organization cares about." --changelog CHANGELOG-0.7.0.md --repository https://github.com/acme/weather --commit 3f2a9c1d0b8e7f6a5c4d3e2f1a0b9c8d7e6f5a4b --tag v0.7.0
```

```
added weather 0.7.0 as packages/weather/0.7.0.esplugin (index sequence 2)
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
```

`market add` reads the package with the rules EpicStaff applies at upload, writes it to
`packages/<id>/<version>.esplugin` signed with the market's key, and lists the version in
`index.json` with what its manifest says (the platform versions, access, permissions, outbound
hosts and database) and the copy's SHA-256 and size. The index's sequence goes up by one, it
names the sequence of the folder's `revocations.json`, and it is valid for 30 more days
(`--valid-for-days` changes that). Every option is in the
[command-line reference](../reference/cli.md#epicstaff-plugin-market-add).

The plugin's name and publisher come from the manifest of its newest version. The summary is the
one you give, else the one already listed, else the manifest's description shortened to 160
characters. The description follows the newest version's manifest until you set one with
`market listing` (next step); after that, adding a version keeps yours.

`market add` refuses, and changes nothing, when the version is already listed, when the package
breaks a rule or declares more than 100 `access` resource types (the most a market lists), when
the index lists an entry this SDK cannot read, when the index names a newer `revocations.json`
than the folder holds (copy the market's current one in first), or when the key is not an
active signing key of the market.

## 4. Describe the plugin for the Store

The Store shows more than the manifest says: a Markdown description, links, categories, an icon
and screenshots. Set them with `market listing`, once a version of the plugin is listed:

```bash
epicstaff-plugin market listing acme-market weather --key ~/keys/acme-market.key --description DESCRIPTION.md --data-disclosure DATA.md --category productivity --tag forecast --homepage https://weather.acme.example --support-url https://weather.acme.example/help --privacy-policy-url https://weather.acme.example/privacy --icon icon.svg --screenshot forecast.png "The week ahead for every place you follow" --screenshot radar.webp "Rain radar"
```

```
copied packages/weather/media/5c1e…9a0f.svg
copied packages/weather/media/0b7d…41c2.png
copied packages/weather/media/e93a…7d15.webp
updated the listing of weather (index sequence 3)
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
```

Each image is checked as EpicStaff checks it, then copied into the market under its SHA-256
(`packages/<id>/media/<sha256>.<extension>`) and named in the index with its hash and size, so the
index's signature covers the image too:

| Image | Format | At most |
|---|---|---|
| `--icon` | PNG, or an SVG with no script, event handler, outside reference, animation or DOCTYPE | 64 KiB |
| `--screenshot`, up to 10 | PNG, JPEG or WebP; the first bytes must match the extension | 1 MiB each |

Write the description and the data disclosure for the people who will read them in the Store,
which shows Markdown with a few rules ([What the Store shows](../reference/market-protocol.md#what-the-store-shows)):
no raw HTML, no images inside the text (show them as screenshots), and only `https://` and
`mailto:` links.

Run it again whenever the listing changes. A field you leave out keeps what the listing holds;
`--category`, `--tag` and `--screenshot` replace the whole list when given; `--clear <field>`
removes one, such as `--clear screenshots`. Every run publishes a new index, like `market add`.
Images the listing no longer names stay in the folder, since a deployment still syncing the
previous index may download them; delete them once you no longer serve that index. Every option
is in the [command-line reference](../reference/cli.md#epicstaff-plugin-market-listing).

## 5. Check the folder

```bash
epicstaff-plugin market check acme-market
```

```
valid: market 'Acme plugins', index sequence 2 (1 plugins, 1 versions), revocations sequence 1
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
```

It checks the folder the way EpicStaff checks a market, every package it lists (present, with
the listed SHA-256 and size, the listed plugin and version, signed with a market key) and every
image (present, with the listed SHA-256 and size, and following the image rules). It
also compares the index's `revocations_sequence` with the folder's `revocations.json`: an older
list than the index names is refused, as EpicStaff refuses it, and an index that names an older
list than the folder holds is a problem too, since that index was signed before the current
revocations. An index entry this SDK cannot read is a problem here, though EpicStaff would only
skip it ([Versioning](../reference/market-protocol.md#versioning)). Give
`--public-key` with your public key to check against that key alone, as a deployment that pinned
it does. A problem is printed as a `loc: message` line, and the command exits `1`.

## 6. Publish the folder

Copy the whole folder to an HTTPS address that serves the files byte for byte: a static web
server, a bucket, or a Git hosting service's raw file address. Then check what deployments will
see:

- `https://<address>/market.json` answers `200` with the file itself, not a redirect: EpicStaff
  does not follow redirects, so give operators the final address.
- The server does not change the files: no minifying, no rewriting line endings, and no
  compression on the fly (EpicStaff refuses an answer with a `Content-Encoding`). A byte changed
  in transit fails the signature, and EpicStaff keeps showing the last good listing.
- Each file arrives within 20 seconds, and all six within 45.
- The address is on the public internet; EpicStaff refuses addresses that resolve to private
  networks.

Give operators the address, the key id and the fingerprint through a channel they trust, such as
your website over HTTPS. They compare them with what EpicStaff shows before they confirm the
market ([Add a market source](../operator/add-a-market-source.md)).

## Publish again

Publish a new version with `market add`, or a new listing with `market listing`, and copy the
folder again, in this order:

1. the packages and images, before the index that lists them;
2. `revocations.json` and its signature, before the index that names it;
3. `index.json` and its signature, together.

Deployments refuse an index whose signature does not match it, and keep their last good listing
until the pair is complete. They also refuse a `revocations.json` older than the one the index
names (`market_rolled_back`): an index copied before its revocation list leaves every deployment
that syncs in between failing until the list arrives. Check the folder with `market check` before
you copy it: it reports an index and a revocation list that do not go together.

`index.json` expires: publish again before `expires_at`. Past it, deployments still list your
plugins but install none of them until they sync a fresh index. Adding a version sets a new
expiry. Never serve an older index or revocation list again: deployments refuse a `sequence` lower
than the last they accepted. A new `revocations.json` always comes with a new index that names
it; publish both, the list first.

Never edit the JSON files by hand after signing: any change breaks their signatures.

## Revoke a release

Revoke a version when no deployment should run it any more: it has a security flaw, it leaks
data, it breaks people's work, or its package should never have been signed. Publish the fixed
version first, so that you can name it as the replacement:

```bash
epicstaff-plugin market add acme-market weather-0.7.1.esplugin --key ~/keys/acme-market.key
epicstaff-plugin market revoke acme-market weather --key ~/keys/acme-market.key --version 0.7.0 --reason "Sends the API key in its query string. Fixed in 0.7.1." --replacement 0.7.1
```

```
revoked weather 0.7.0 (revocations sequence 2, index sequence 5)
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
```

`market revoke` adds an entry to `revocations.json` and publishes a new index that names it,
both signed again. Repeat `--version` for each version, or give `--all-versions` to revoke every
version of a plugin you no longer vouch for. The reason is plain text of at most 200 characters,
and every SuperAdmin who runs the version reads it: say what is wrong and what to do. Nothing is
removed from the index or the folder. You may revoke a plugin or a version the index no longer
lists, since deployments may still run it; the command prints a `note:` line for each. Every
option is in the [command-line reference](../reference/cli.md#epicstaff-plugin-market-revoke).
`epicstaff-plugin` has no command to take a revocation back: think before you publish one.

Copy the folder as for any publication ([Publish again](#publish-again)): `revocations.json`
before the index that names it. A deployment that syncs the new pair:

- refuses to install a revoked version from the Store, and to approve a package of it waiting for
  review (`market_release_revoked`);
- never offers a revoked version as an update, and never installs it by itself;
- where a plugin installed from your market runs a revoked version, shows a warning with your
  market's name and your reason on the plugin's page, and emails its SuperAdmins once, when it
  has an SMTP relay;
- does not stop, suspend or uninstall the plugin. A SuperAdmin decides: update it, suspend it in
  organizations, or uninstall it.

Only deployments that installed the plugin from your market are warned. The same plugin
installed from an upload or from another market is not. See [What EpicStaff does with
revocations](../reference/market-protocol.md#what-epicstaff-does-with-revocations).

**The replacement.** `--replacement` names a stable version this market lists and does not
revoke; the command refuses anything else, and it cannot go with `--all-versions`. Deployments
show it in the warning. Where it is newer than the installed version, the plugin's page offers
it as an update, reviewed as any update, or installed by itself on a source that updates
automatically when it asks for nothing new. Where it is older, the warning says so: EpicStaff
never installs an older version over a newer one. Leave `--replacement` out when there is no fix
yet, and publish one later with `market add`: deployments offer it as an ordinary update.

**Expiry.** A revocation reaches a deployment only with a fresh publication. Until the index a
deployment already accepted expires, a host that keeps serving that older pair, by mistake or
because it was tampered with, keeps the revocation from it ([Expiry and
replay](../reference/market-protocol.md#expiry-and-replay)). `--valid-for-days` sets when the
new index expires, as for `market add`; a shorter validity bounds that window for the next
revocation, at the cost of publishing more often. Once accepted, a revocation stays with the
deployment, but the index that carried it still expires: publish again before its `expires_at`,
or deployments install nothing from your market until you do. `market add`, `market listing` and
`market revoke` each sign a new index with a new expiry; `market listing <plugin>` with only
`--key` and `--valid-for-days` changes nothing else.
