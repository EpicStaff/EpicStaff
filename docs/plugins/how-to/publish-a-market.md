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

The plugin's name, description and publisher come from the manifest of its newest version. The
summary is the one you give, else the one already listed, else the manifest's description
shortened to 160 characters.

`market add` refuses, and changes nothing, when the version is already listed, when the package
breaks a rule or declares more than 100 `access` resource types (the most a market lists), when
the index lists an entry this SDK cannot read, when the index names a newer `revocations.json`
than the folder holds (copy the market's current one in first), or when the key is not an
active signing key of the market.

## 4. Check the folder

```bash
epicstaff-plugin market check acme-market
```

```
valid: market 'Acme plugins', index sequence 2 (1 plugins, 1 versions), revocations sequence 1
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
```

It checks the folder the way EpicStaff checks a market, and every package it lists: present,
with the listed SHA-256 and size, the listed plugin and version, signed with a market key. It
also compares the index's `revocations_sequence` with the folder's `revocations.json`: an older
list than the index names is refused, as EpicStaff refuses it, and an index that names an older
list than the folder holds is a problem too, since that index was signed before the current
revocations. An index entry this SDK cannot read is a problem here, though EpicStaff would only
skip it ([Versioning](../reference/market-protocol.md#versioning)). Give
`--public-key` with your public key to check against that key alone, as a deployment that pinned
it does. A problem is printed as a `loc: message` line, and the command exits `1`.

## 5. Publish the folder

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

Publish a new version with `market add` and copy the folder again, in this order:

1. the packages, before the index that lists them;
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
