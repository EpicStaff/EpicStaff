# Command-line tool (`epicstaff-plugin`)

`epicstaff-plugin` checks, packs and signs plugins, runs a plugin's backend on your machine
against a local EpicStaff, and builds a plugin market. It is part of the [Python SDK](python-sdk.md), in the EpicStaff
repository at `src/plugin_sdk` (Python 3.12 or 3.13), and is not on an index yet:
[Get the tools](../README.md#get-the-tools) says how to get it.

From an EpicStaff checkout, run it through [uv](https://docs.astral.sh/uv/) without installing
anything:

```bash
uv run --frozen --project src/plugin_sdk epicstaff-plugin --help
```

or install it once with `uv tool install ./src/plugin_sdk` and call `epicstaff-plugin` directly.
`epicstaff-plugin dev` is the exception: it imports your backend, so it runs from your plugin's
own virtual environment, where your backend's lock is installed
([Develop the backend on your machine](../how-to/local-development.md#develop-the-backend-on-your-machine)).

| Command | What it does |
|---|---|
| [`validate`](#epicstaff-plugin-validate) | Checks a source directory or a built package against the rules EpicStaff applies at upload |
| [`pack`](#epicstaff-plugin-pack) | Builds a deterministic `.esplugin` package, with the backend's wheels, signed or not |
| [`keygen`](#epicstaff-plugin-keygen) | Creates a signing key pair |
| [`sign`](#epicstaff-plugin-sign) | Adds or replaces a package's signature |
| [`verify`](#epicstaff-plugin-verify) | Says whether a package installs as Trusted or Untrusted |
| [`schema`](#epicstaff-plugin-schema) | Writes the manifest's JSON Schema |
| [`market init`](#epicstaff-plugin-market-init) | Creates a market folder signed with your key |
| [`market add`](#epicstaff-plugin-market-add) | Publishes a package in a market, re-signed with the market's key |
| [`market listing`](#epicstaff-plugin-market-listing) | Sets what the Store shows about a listed plugin: description, links, icon and screenshots |
| [`market revoke`](#epicstaff-plugin-market-revoke) | Pulls back versions of a plugin: EpicStaff refuses to install them and warns where they are installed |
| [`market set-access`](#epicstaff-plugin-market-set-access) | Says in `market.json` whether the market's host asks for a read token |
| [`market rotate-key`](#epicstaff-plugin-market-rotate-key) | Announces a new signing key, endorsed by the current one |
| [`market finish-rotation`](#epicstaff-plugin-market-finish-rotation) | Switches to the announced key: re-signs packages and files with it and drops the old key |
| [`market check`](#epicstaff-plugin-market-check) | Checks a market folder as EpicStaff would, packages and images included |
| [`market schema`](#epicstaff-plugin-market-schema) | Writes the JSON Schemas of the market files |
| [`market login`](#epicstaff-plugin-market-login) | Checks a developer API token with a market service and keeps it for that market |
| [`market logout`](#epicstaff-plugin-market-logout) | Forgets the token kept for a market |
| [`market upload`](#epicstaff-plugin-market-upload) | Uploads a package you built and signed to a market service, for its review |
| [`market upload-status`](#epicstaff-plugin-market-upload-status) | Shows the state of an upload |
| [`market key-proof`](#epicstaff-plugin-market-key-proof) | Signs a market's key-proof challenge, to register your public key with it |
| [`dev`](#epicstaff-plugin-dev) | Runs your plugin's backend on your machine, for an EpicStaff in development mode |

## Exit codes and output

Every command exits with:

| Code | Meaning |
|---|---|
| `0` | It succeeded. `verify` also exits `0` for an Untrusted package; `dev` when you stop it |
| `1` | The source or package breaks a rule, or `dev` could not start |
| `2` | It was called wrongly: a missing file, a bad option, an output that already exists |
| `3` | `market upload --wait` only: the market accepted the upload, but the wait ended before it decided ([`market upload`](#epicstaff-plugin-market-upload)) |

A rule a package breaks is printed on standard output as one `loc: message` line per problem,
with the same `loc` EpicStaff's upload answers with ([Manifest and package
format](manifest.md#errors)):

```
manifest.id: 'admin' is reserved
package.spa/passwd: is a symbolic link
```

A wrong call is printed on standard error as `epicstaff-plugin: error: <message>`. Every command
takes `--help`.

## `epicstaff-plugin validate`

Usage: `epicstaff-plugin validate <target> [--spa-dir <directory>]`

| Argument | Meaning |
|---|---|
| `<target>` | A plugin source directory, or a built `.esplugin` file |
| `--spa-dir <directory>` | The built single-page app, checked with a source directory. Not allowed with a package (exit `2`) |

```bash
epicstaff-plugin validate plugin-samples/weather --spa-dir plugin-samples/weather/spa/dist
epicstaff-plugin validate weather-0.7.0.esplugin
```

It checks every rule of [Manifest and package format](manifest.md) that does not depend on a
deployment: the deployment's permission catalog and its platform maximums are checked only by
EpicStaff, at upload. That includes the secret scan: a file that holds an EpicStaff key or a
runtime file is refused ([Keep secrets out of a package](../how-to/sign-and-package.md#keep-secrets-out-of-a-package)).

| Output | When |
|---|---|
| `valid: <id> <version> (source)` | A source directory passed |
| `valid: <id> <version> (signature present)` or `(signature absent)` | A package passed. Whether the signature is trusted is `verify`'s question |
| `note: the single-page app was not checked; pass the built app with --spa-dir` | A source with an `spa` section, without `--spa-dir` |
| `note: backend/requirements.lock does not pin epicstaff-plugin; pack with --local-wheel <epicstaff-plugin wheel> to add it` | A source whose lock does not pin the SDK yet. A package must pin it |

## `epicstaff-plugin pack`

Usage: `epicstaff-plugin pack <source> --out <file> [--spa-dir <directory>] [--spa-lock <file>] [--key <secret key>] [--download-wheels] [--platform <tag>]... [--local-wheel <wheel>]...`

| Argument | Meaning |
|---|---|
| `<source>` | The plugin source directory |
| `--out <file>` | Required. The package to write. An existing file is replaced |
| `--spa-dir <directory>` | The built single-page app; required when the manifest has `spa`. Its files become `spa/` in the package |
| `--spa-lock <file>` | The single-page app's `package-lock.json`, packed as `locks/spa/package-lock.json` so the signature covers it; a market checks the app's dependencies against it. Only with an `spa` manifest section. Default: `<source>/spa/package-lock.json`, then `package-lock.json` in the folder above `--spa-dir`, the first that is a regular file. None found is a `warning:` line, not an error, but a market blocks an app without its lock. At most 32 MiB |
| `--key <secret key>` | An unencrypted minisign secret key to sign with. Without it the package is unsigned |
| `--download-wheels` | Downloads a binary wheel of every `backend/requirements.lock` entry for each target platform into the package's `backend/wheels/`, with `pip download` and the lock's hashes. Needs `pip` in the Python that runs `epicstaff-plugin`. Refused (exit `2`) when the source keeps its own `backend/wheels/` |
| `--platform <tag>` | A Linux wheel platform to download for; repeat for more. Only with `--download-wheels`. Default: `manylinux_2_28_x86_64` and `manylinux_2_28_aarch64`, the platforms EpicStaff's plugin node runs on |
| `--local-wheel <wheel>` | A wheel no index has, such as the SDK wheel, added to `backend/wheels/` and pinned in the **packaged** lock. Repeat for more |

```bash
epicstaff-plugin pack plugin-samples/weather --spa-dir plugin-samples/weather/spa/dist --download-wheels --local-wheel dist/epicstaff_plugin-0.1.0-py3-none-any.whl --key ~/keys/acme-plugins.key --out weather-0.7.0.esplugin
```

It prints the [open-code notice](../README.md#before-you-start) first, then validates the source,
writes `CONTENTS.json`, signs it when `--key` is given, writes the package, and reads it back
with the rules EpicStaff applies. For a plugin with an app it says which lock it packed
(`note: packing <file> as locks/spa/package-lock.json`) or warns that it found none. On success
it prints
`packed <file> (<id> <version>, <n> files, unsigned)` or `(…, signed with key <key id>)`. A
problem at any step is printed as `loc: message` lines, exit `1`, and no package is left behind.

The package is deterministic, it copies `backend/` and `database/` as it finds them apart from
`__pycache__`, `.DS_Store` and `backend/requirements.in`, and it never writes into the source:
[Sign and package a plugin](../how-to/sign-and-package.md) has the details.

## `epicstaff-plugin keygen`

Usage: `epicstaff-plugin keygen --out <prefix>`

| Argument | Meaning |
|---|---|
| `--out <prefix>` | Required. Writes `<prefix>.key`, the secret key, readable by you only, and `<prefix>.pub`, the public key. Exit `2` when either file exists: `keygen` never overwrites a key |

```bash
epicstaff-plugin keygen --out ~/keys/acme-plugins
```

```
key id: 41B1052724E3F245
fingerprint: SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
secret key: /home/you/keys/acme-plugins.key (unencrypted; keep it private)
public key: /home/you/keys/acme-plugins.pub
PLUGINS_TRUSTED_SIGNING_KEYS entry: acme-plugins:RWRF8uMkJwWxQWjHvGCM65zBNxFclRsPWqGCgGZJfcTC4RCg+93o19KJ
```

The files are minisign keys. The name in the last line is the prefix's file name, with any
character but letters, digits, `.`, `_` and `-` turned into `-`, at most 64 characters; it is
only a label, and operators may choose their own.

The fingerprint is `SHA256:` and the unpadded base64 of the SHA-256 of the public key. The key id
is chosen at random, so only the fingerprint identifies the key: when someone has to recognize
your key, give them both ([Keys](../explanation/trust-and-signing.md#keys)).

## `epicstaff-plugin sign`

Usage: `epicstaff-plugin sign <package> --key <secret key>`

| Argument | Meaning |
|---|---|
| `<package>` | A built `.esplugin` file |
| `--key <secret key>` | Required. An unencrypted minisign secret key |

```bash
epicstaff-plugin sign weather-0.7.0.esplugin --key ~/keys/acme-plugins.key
```

It replaces the package's signature, if it has one, in place, and prints
`signed <package> with key <key id>`. A package that breaks a rule, its old signature aside, is
refused with `loc: message` lines, exit `1`. To sign with a password-protected key, use
minisign itself: [Sign or re-sign](../how-to/sign-and-package.md#4-sign-or-re-sign).

## `epicstaff-plugin verify`

Usage: `epicstaff-plugin verify <package> [--trusted-key <name>:<public key>]...`

| Argument | Meaning |
|---|---|
| `<package>` | A built `.esplugin` file |
| `--trusted-key <name>:<public key>` | A key to trust, as an entry of `PLUGINS_TRUSTED_SIGNING_KEYS`; repeat for more. A malformed entry is exit `2` |

```bash
epicstaff-plugin verify weather-0.7.0.esplugin --trusted-key acme-plugins:RWRF8uMkJwWxQWjHvGCM65zBNxFclRsPWqGCgGZJfcTC4RCg+93o19KJ
```

| Output | Exit | Meaning |
|---|---|---|
| `trusted`, `key id: <key id>`, `key name: <name>` | `0` | Signed with one of the keys, and the signature verifies |
| `untrusted`, `key id: <key id>` | `0` | Signed with a key not given; EpicStaff installs it with an Untrusted warning |
| `untrusted`, `key id: none (unsigned)` | `0` | Not signed |
| `invalid`, `key id: <key id>`, `reason: <reason>` | `1` | The signature does not belong to this package; EpicStaff refuses it |
| `invalid`, then `loc: message` lines | `1` | The package breaks a rule |

[Trust and signing](../explanation/trust-and-signing.md) explains each result.

## `epicstaff-plugin schema`

Usage: `epicstaff-plugin schema --out <file>`

| Argument | Meaning |
|---|---|
| `--out <file>` | Required. Where to write the manifest's JSON Schema. Exit `2` when it cannot be written |

```bash
uv run --frozen --project src/plugin_sdk epicstaff-plugin schema --out docs/plugins/reference/manifest.schema.json
```

It prints `wrote <file>`. [`manifest.schema.json`](manifest.schema.json) is generated this way.

## `epicstaff-plugin market init`

Usage: `epicstaff-plugin market init <directory> --key <secret key> --name <name> [--description <text>] [--homepage <url>] [--contact <address>] [--access public|token]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder, made if missing. Exit `2` when it already holds a market file |
| `--key <secret key>` | Required. The market's unencrypted minisign secret key, listed as its active signing key |
| `--name <name>` | Required. The market's name, 1–64 characters, shown in EpicStaff |
| `--description <text>` | One paragraph about the market, 1–500 characters |
| `--homepage <url>` | The market's web page, an `https://` URL |
| `--contact <address>` | An e-mail address or URL to reach the market's operator |
| `--access public` or `--access token` | Whether the market's host asks for a read token (`market.json`'s `access`). Default `public`. The host enforces it, not the files: see [Make the market private](../how-to/publish-a-market.md#make-the-market-private). Change it later with [`market set-access`](#epicstaff-plugin-market-set-access) |

```bash
epicstaff-plugin market init acme-market --key ~/keys/acme-market.key --name "Acme plugins" --contact plugins@acme.example
```

It writes `market.json`, an empty `revocations.json` (sequence 1) and an empty `index.json`
(sequence 1, `revocations_sequence` 1, valid for 30 days), each with its `.minisig`, and prints
`initialised market '<name>' in <directory>`, `key id: <key id>` and
`fingerprint: <fingerprint>`. A value the [market protocol](market-protocol.md#marketjson)
refuses is printed as `loc: message` lines, exit `1`, and nothing is written.

## `epicstaff-plugin market add`

Usage: `epicstaff-plugin market add <directory> <package> --key <secret key> [--summary <text>] [--channel stable|beta] [--changelog <file>] [--repository <url>] [--commit <commit>] [--tag <tag>] [--source-visibility public|private] [--built-by market|developer] [--declared-repository <url> --declared-commit <commit>] [--valid-for-days <days>]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `<package>` | The `.esplugin` file to publish. A signature it carries is replaced |
| `--key <secret key>` | Required. A key that may publish in the market: an active signing key, or, while the market [rotates its key](#epicstaff-plugin-market-rotate-key), only the retiring key (exit `2` otherwise) |
| `--summary <text>` | One line for the store, 1–160 characters. Default: the summary already listed, else the manifest's description shortened to 160 characters |
| `--channel stable` or `--channel beta` | The release channel. Default `stable` |
| `--changelog <file>` | A UTF-8 Markdown file with this version's changes |
| `--repository <url>` | The plugin's repository, an `https://` URL |
| `--commit <commit>` | The commit the package was built from, 40 or 64 lower-case hexadecimal digits. Needs `--repository` (exit `2` otherwise); both become the version's `source` |
| `--tag <tag>` | The tag of that commit. Needs `--commit` (exit `2` otherwise) |
| `--source-visibility public` or `--source-visibility private` | Whether the repository is public or private, written as the source's `visibility`. Needs `--commit` (exit `2` otherwise). Left out, the visibility is unknown |
| `--built-by market` or `--built-by developer` | Who built the package, written as the version's [`build`](market-protocol.md#who-built-a-version). `market`: you built it from `--commit`. `developer`: its developer built it and handed it to you; such a version has no source, so `--commit` with it is exit `2`. Left out, the index does not say |
| `--declared-repository <url>`, `--declared-commit <commit>` | The `https://` repository and commit the developer says they built from, written as `build.declared_source`. Both together, and only with `--built-by developer` (exit `2` otherwise). Published, and shown as declared by the developer, not verified |
| `--valid-for-days <days>` | Days until the index expires, 1–365. Default `30` |

```bash
epicstaff-plugin market add acme-market weather-0.7.0.esplugin --key ~/keys/acme-market.key --channel beta --valid-for-days 14
```

It reads the package with the rules EpicStaff applies at upload, writes it to
`packages/<id>/<version>.esplugin` signed with the market's key, lists the version in
`index.json` with what the manifest says and the written file's SHA-256 and size, raises the
index's sequence by one, sets its `revocations_sequence` to the sequence of the folder's
`revocations.json`, and sets a new `generated_at` and `expires_at`. The plugin's name and
publisher are taken from the manifest when this is its newest version, and so is its
description, unless the listed description differs from the previous newest version's manifest:
a Markdown description set with [`market listing`](#epicstaff-plugin-market-listing) stays. It
prints
`added <id> <version> as <path> (index sequence <n>)`, `key id: <key id>` and
`fingerprint: <fingerprint>`.

Nothing is written when it refuses: a version already listed (build metadata aside), a package
file already there, or an index that names a newer `revocations.json` than the folder holds is
exit `2`; a package that breaks a rule or declares more than 100 `access`
resource types, or options the index refuses, are `loc: message` lines, exit `1`.

## `epicstaff-plugin market listing`

Usage: `epicstaff-plugin market listing <directory> <plugin> --key <secret key> [--summary <text>] [--description <file>] [--data-disclosure <file>] [--category <slug>]... [--tag <slug>]... [--homepage <url>] [--support-url <url>] [--privacy-policy-url <url>] [--repository <url>] [--icon <file>] [--screenshot <file> [<caption>]]... [--clear <field>]... [--valid-for-days <days>]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `<plugin>` | The id of a plugin the market lists. Exit `2` when it lists no version of it yet: publish one with [`market add`](#epicstaff-plugin-market-add) first |
| `--key <secret key>` | Required. A key that may publish in the market: an active signing key, or, while the market [rotates its key](#epicstaff-plugin-market-rotate-key), only the retiring key (exit `2` otherwise) |
| `--summary <text>` | One line for the Store, 1–160 characters |
| `--description <file>` | A UTF-8 Markdown file describing the plugin, at most 20000 characters |
| `--data-disclosure <file>` | A UTF-8 Markdown file saying what data the plugin sends where, at most 5000 characters |
| `--category <slug>` | A category, repeated for each, at most 5. Replaces the listed categories |
| `--tag <slug>` | A tag, repeated for each, at most 20. Replaces the listed tags |
| `--homepage <url>`, `--support-url <url>`, `--privacy-policy-url <url>`, `--repository <url>` | The plugin's web page, where its users get help, its privacy policy and its repository, each an `https://` URL |
| `--icon <file>` | A PNG or SVG file of at most 64 KiB. An SVG must be inert, as a package icon must ([Manifest](manifest.md)) |
| `--screenshot <file> [<caption>]` | A PNG, JPEG or WebP file of at most 1 MiB, and an optional caption of 1–160 characters on one line. Repeat it for each screenshot, at most 10, in the order the Store shows them. Replaces the listed screenshots |
| `--clear <field>` | Removes a field from the listing, repeated for each: `description`, `data_disclosure`, `categories`, `tags`, `homepage`, `support_url`, `privacy_policy_url`, `repository`, `icon` or `screenshots`. A field both given and cleared is exit `2` |
| `--valid-for-days <days>` | Days until the index expires, 1–365. Default `30` |

```bash
epicstaff-plugin market listing acme-market weather --key ~/keys/acme-market.key --description DESCRIPTION.md --category productivity --icon icon.svg --screenshot forecast.png "The week ahead" --screenshot radar.webp
```

A field you do not give keeps what the listing holds. Each image is checked as EpicStaff checks
it when it syncs ([Images](market-protocol.md#images)): its extension, its size, and that its
first bytes are the format the extension names. It is then copied to
`packages/<plugin>/media/<sha256><extension>`, with the extension in lower case, and named in the
index by path, SHA-256 and size; an image the folder already holds under that name is not copied
again. Images the listing no longer names stay in the folder. The index's sequence goes up by one,
its `revocations_sequence` becomes the sequence of the folder's `revocations.json`, and it gets a
new `generated_at` and `expires_at`. It prints `copied <path>` for each image written, then
`updated the listing of <plugin> (index sequence <n>)`, `key id: <key id>` and
`fingerprint: <fingerprint>`.

Nothing is written when it refuses. An image that is missing, of a format its kind does not
allow, over its cap or not the format its extension names, a field both given and cleared, or
an index that names a newer `revocations.json` than the folder holds is exit `2`. A value the
index refuses (a category that is not a slug, an `http://` URL, a caption on two lines) is
printed as `loc: message` lines, exit `1`.

## `epicstaff-plugin market revoke`

Usage: `epicstaff-plugin market revoke <directory> <plugin> --key <secret key> (--version <version>... | --all-versions) --reason <text> [--replacement <version>] [--valid-for-days <days>]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `<plugin>` | The id of the plugin. It may be one the index no longer lists |
| `--key <secret key>` | Required. A key that may publish in the market: an active signing key, or, while the market [rotates its key](#epicstaff-plugin-market-rotate-key), only the retiring key (exit `2` otherwise) |
| `--version <version>` | A version to revoke, repeated for each. Versions compare as SemVer, build metadata aside. Give `--version` or `--all-versions`, not both (exit `2` otherwise) |
| `--all-versions` | Revoke every version of the plugin, published or not (`"versions": "*"`) |
| `--reason <text>` | Required. Why, in plain text of 1–200 characters with no control character. It is shown to the SuperAdmins of every EpicStaff that runs a revoked version |
| `--replacement <version>` | A stable version of the plugin this market lists, and does not revoke, to update to instead. Not with `--all-versions` (exit `2`) |
| `--valid-for-days <days>` | Days until the index expires, 1–365. Default `30` |

```bash
epicstaff-plugin market revoke acme-market weather --key ~/keys/acme-market.key --version 0.7.0 --reason "Sends the API key in its query string. Fixed in 0.7.1." --replacement 0.7.1
```

It adds an entry to `revocations.json` with the plugin, the versions (or `"*"`), the reason,
the replacement and the time of revoking, raises the list's sequence by one and sets a new
`generated_at`. It then raises the index's sequence by one, sets its `revocations_sequence` to
the list's new sequence, and sets a new `generated_at` and `expires_at`. Both files are signed
again, and `revocations.json` is written before the index that names it. Nothing is removed from
the index or the folder: the Store marks a revoked version, and EpicStaff refuses to install it.
It prints `revoked <plugin> <version>, <version> (revocations sequence <n>, index sequence <m>)`,
or `revoked every version of <plugin> (…)` for `--all-versions`, then a `note: <text>` line for
the plugin, or each version, that the index does not list, then `key id: <key id>` and
`fingerprint: <fingerprint>`. An unlisted plugin or version is revoked all the same: it may have
been removed from the index while deployments still run it.

Nothing is written when it refuses. Each of these is exit `2`: neither or both of `--version`
and `--all-versions`; a version given twice; a version the list already revokes, or a plugin
whose every version it already revokes; a `--replacement` with `--all-versions`, one that is not
a stable version of the plugin in the index, or one that is revoked, by an earlier entry or by
this one; and an index that names a newer `revocations.json` than the folder holds. Revoking
every version when some are already revoked is allowed: the earlier entries keep their reasons.
A version that is not SemVer, or a reason that breaks the rules, is printed as `loc: message`
lines, exit `1`.

## `epicstaff-plugin market set-access`

Usage: `epicstaff-plugin market set-access <directory> --key <secret key> --access public|token`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `--key <secret key>` | Required. A key that may publish in the market, as for [`market add`](#epicstaff-plugin-market-add) (exit `2` otherwise) |
| `--access public` or `--access token` | Required. `token` says that the market's host asks for a read token on every request but images; `public` that it does not |

```bash
epicstaff-plugin market set-access acme-market --key ~/keys/acme-market.key --access token
```

It sets `access` in `market.json` and signs it again; nothing else changes. It prints
`market '<name>' access: <access>`, `key id: <key id>` and `fingerprint: <fingerprint>`.
`access` only tells EpicStaff and people what to expect: the host's own configuration is what
asks for the token ([Make the market private](../how-to/publish-a-market.md#make-the-market-private)).

## `epicstaff-plugin market rotate-key`

Usage: `epicstaff-plugin market rotate-key <directory> --key <secret key> --new-public-key <public key>`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `--key <secret key>` | Required. The key the market signs with now: an active signing key (exit `2` otherwise) |
| `--new-public-key <public key>` | Required. The new key's public key in its one-line form (`RW…`, the last line of its `.pub` file). Its secret key is not needed until [`market finish-rotation`](#epicstaff-plugin-market-finish-rotation). A malformed key is exit `2` |

```bash
epicstaff-plugin market rotate-key acme-market --key ~/keys/acme-market.key --new-public-key RWQ26xzBvuYCs6QyA7tMXo/Ic2/YPSu3Cp7HWalI3hDYeyD1QQT6ej1R
```

It writes `market.json` listing the current key as `retiring` and the new key as `active`,
signed with the current key: that signature is what tells an EpicStaff that pinned the current
key that the new one is the market's. Nothing else changes. Until the rotation finishes, keep
publishing with the retiring key; the new key may not publish yet. It prints
`announced key <new key id> as the market's new key, replacing key <key id>`,
`retiring key id: <key id>`, `retiring fingerprint: <fingerprint>`, `new key id: <key id>` and
`new fingerprint: <fingerprint>`, then what to do next: give the new key id and fingerprint to
the SuperAdmin of every EpicStaff that added the market, through a channel other than the
market, and run `market finish-rotation` once they have confirmed it.

Nothing is written when it refuses, exit `2`: the market is already rotating its key, `--key` is
not an active key, the new key is already listed, or `market.json` already lists 8 keys.
[Rotate the market's key](../how-to/publish-a-market.md#rotate-the-markets-key) walks through a
rotation.

## `epicstaff-plugin market finish-rotation`

Usage: `epicstaff-plugin market finish-rotation <directory> --key <secret key> [--valid-for-days <days>]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `--key <secret key>` | Required. The new key's secret key: the key `market.json` lists as `active` during the rotation (exit `2` otherwise) |
| `--valid-for-days <days>` | Days until the index expires, 1–365. Default `30` |

```bash
epicstaff-plugin market finish-rotation acme-market --key ~/keys/acme-market-2.key
```

It re-signs with the new key every listed package the retiring key signed, publishes the index
with each package's new SHA-256 and size (sequence raised by one, a new `generated_at` and
`expires_at`), signs `revocations.json` again with the new key (same bytes, same sequence), and
last writes `market.json` without the retiring key, signed with the new key. Every package is
re-signed and checked before any is replaced. It prints
`finished the rotation to key <key id>: re-signed <n> packages (index sequence <m>)`, a
`retired key id: <key id>` line for each key it dropped, then `key id: <key id>` and
`fingerprint: <fingerprint>`.

Nothing is written when it refuses, exit `2`: the market is not rotating its key; `--key` is not
the new key; a listed package is missing, cannot be read, holds another plugin or version than
the index lists, or does not carry a valid signature by a key `market.json` lists; a package the
retiring key signed is not the file the index lists (another SHA-256 or size: put the published
file back); or the index names a newer `revocations.json` than the folder holds.

If it stops part-way (a full disk, or the process killed), run it again with the same key:

- stopped while replacing packages: a package the new key already signed is left as it is, and
  every hash is taken from the files;
- stopped while replacing `revocations.json`, `index.json`, `market.json` and their signatures,
  where a file and its signature may disagree and no other command can read the folder: those
  files were first written next to their targets as `.<name>.finishing`, and the next run moves
  the rest into place once they verify with the new key and match the packages. It then prints
  `re-signed 0 packages` and no `retired key id` line. Run with another key, it refuses (exit
  `2`) and keeps them.

Copy the folder to the host only after a run that ended with exit `0`.

## `epicstaff-plugin market check`

Usage: `epicstaff-plugin market check <directory> [--public-key <public key>]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder |
| `--public-key <public key>` | The market key EpicStaff pinned, in its one-line form (`RW…`). Without it, `market.json` must verify with a key it lists itself. A malformed key is exit `2` |

```bash
epicstaff-plugin market check acme-market --public-key RWRF8uMkJwWxQWjHvGCM65zBNxFclRsPWqGCgGZJfcTC4RCg+93o19KJ
```

It checks the three files and their signatures as EpicStaff does on a sync
([What EpicStaff checks](market-protocol.md#what-epicstaff-checks)), every package the index
lists: present, with the listed SHA-256 and size, the listed plugin and version, and signed with a
market key, and every image the index lists: present, with the listed SHA-256 and size, and
following the [image rules](market-protocol.md#images). A `revocations.json` older than the index's `revocations_sequence` is a problem, as
EpicStaff refuses it. It is stricter than a sync in three ways: an index entry this SDK cannot
read, which EpicStaff would skip ([Versioning](market-protocol.md#versioning)), is a problem; so
is an image reference it cannot use, which EpicStaff would leave out
([Images](market-protocol.md#images)); and so is an index whose `revocations_sequence` is lower
than the folder's `revocations.json`: it was signed before the current revocations.

| Output | Exit | Meaning |
|---|---|---|
| `valid: market '<name>', index sequence <n> (<p> plugins, <v> versions), revocations sequence <m>`, `key id: <key id>`, `fingerprint: <fingerprint>` | `0` | Every check passed; the key is the one that signed `market.json`. While the market rotates its key, a line `rotating: retiring key <key id> (<fingerprint>), new key <key id> (<fingerprint>)` follows, and a `note: <text>` line for an index or `revocations.json` signed with a key other than the retiring one: valid, but an EpicStaff that has not confirmed that key refuses the market until it does |
| `invalid`, then `loc: message` lines | `1` | A check failed. `loc` is a file (`index.json.minisig` for its signature), a rule in a file (`index.plugins[0].summary`), or a package's or an image's path |

## `epicstaff-plugin market schema`

Usage: `epicstaff-plugin market schema --out-dir <directory>`

| Argument | Meaning |
|---|---|
| `--out-dir <directory>` | Required. Where to write `market.schema.json`, `index.schema.json` and `revocations.schema.json`; made if missing. Exit `2` when it cannot be written |

```bash
uv run --frozen --project src/plugin_sdk epicstaff-plugin market schema --out-dir docs/plugins/reference/market
```

It prints `wrote <file>` for each. The [published schemas](market-protocol.md) are generated this
way.

## `epicstaff-plugin market login`

Usage: `epicstaff-plugin market login --market <url> [--token-stdin] [--allow-http]`

Uploading to a market service takes a developer API token, created in the market's console and
shown once. `login` checks it with the market and keeps it for the market's address.

| Argument | Meaning |
|---|---|
| `--market <url>` | Required. The market's address, its origin alone, such as `https://market.example.com`. Only `https://` is accepted |
| `--token-stdin` | Read the token from standard input (one line). Without it, `login` asks for it without echoing it. The token is never an argument, so it stays out of your shell history |
| `--allow-http` | Accept an `http://` address on `localhost` or `127.0.0.1`, for a market in development. Any other `http://` address is exit `2` |

```bash
epicstaff-plugin market login --market https://market.example.com
printf '%s\n' "$MARKET_TOKEN" | epicstaff-plugin market login --market https://market.example.com --token-stdin
```

```
logged in to Acme market at https://market.example.com as Alice Example <alice@example.com>
token: laptop, expires 2027-02-24T10:00:00Z
stored in /home/you/.config/epicstaff-plugin/market-credentials.json
```

It calls the market's `GET /api/cli/whoami` with the token and keeps it only when the market
accepts it, and names the account the token belongs to as `display name <e-mail>`. A `note:` line follows when the market does not accept uploads now, or when
`EPICSTAFF_MARKET_TOKEN` is set, since that variable is used instead of the kept token.

| Exit | Meaning |
|---|---|
| `0` | The market accepted the token, and it is kept |
| `1` | The market refused it: `refused: <code>: <message>` (`token_invalid`, `token_expired`, `token_revoked`, `developer_blocked`), or answered with a redirect, which is never followed. Nothing is kept |
| `2` | The address is not allowed, the text is not a developer API token (they start with `esm_dt_`), or the credentials file cannot be used |

**Where the token is kept.** Tokens are kept per market origin, in
`$XDG_CONFIG_HOME/epicstaff-plugin/market-credentials.json` (`~/.config/...` when
`XDG_CONFIG_HOME` is not set), or `%APPDATA%\epicstaff-plugin\market-credentials.json` on
Windows. The directory is made `0700` and the file is written `0600`, all at once. The origin is
lower-cased and a default port dropped, so `https://Market.Example.com:443/` and
`https://market.example.com` are the same market. On Linux and macOS the commands refuse a file
another user may read or write, or that is not yours, as ssh does: revoke the tokens it held if
someone else may have read them, then `chmod 600` it or log in again.

`EPICSTAFF_MARKET_TOKEN`, when set, is used for every market and is never written: set it from a
secret in CI.

## `epicstaff-plugin market logout`

Usage: `epicstaff-plugin market logout --market <url> [--allow-http]`

| Argument | Meaning |
|---|---|
| `--market <url>` | Required. The market whose token to forget |
| `--allow-http` | As for [`market login`](#epicstaff-plugin-market-login) |

It removes the kept token and prints `removed the token stored for <origin>`, or
`no token is stored for <origin>`. The token itself still works until it expires: revoke it in the
market's console to stop it now.

## `epicstaff-plugin market upload`

Usage: `epicstaff-plugin market upload <package> --market <url> [--repository <url> --commit <commit>] [--wait] [--wait-timeout <minutes>] [--allow-http]`

| Argument | Meaning |
|---|---|
| `<package>` | The `.esplugin` file, signed with a production key you registered with the market ([`market key-proof`](#epicstaff-plugin-market-key-proof)), for a plugin id registered to you. A package with an app carries its lock inside, at `locks/spa/package-lock.json` ([`pack --spa-lock`](#epicstaff-plugin-pack)) |
| `--market <url>` | Required. The market's address. The token kept for exactly this origin is used, or `EPICSTAFF_MARKET_TOKEN` |
| `--repository <url>`, `--commit <commit>` | The `https://` repository and commit (40 or 64 lower-case hexadecimal digits) you built from. Both or neither (exit `2` otherwise). Published in the market's index as declared by you, not verified |
| `--wait` | After the upload is accepted, wait until the build is `ready` to submit, `failed` or `rejected` (or `in_review` or `published`, when it got there meanwhile), asking every 5 seconds and backing off to 30, or longer when the market answers `429` with a `Retry-After` in seconds. It waits through `verifying`, `checking` and `approved`. At `ready` it prints `Ready to submit: open the market console to submit it for review`: submitting is done in the console, never by a token |
| `--wait-timeout <minutes>` | How long `--wait` waits, 1–1440 minutes. Default `30` |
| `--allow-http` | As for [`market login`](#epicstaff-plugin-market-login) |

```bash
epicstaff-plugin market upload weather-0.7.0.esplugin --market https://market.example.com --repository https://github.com/acme/weather --commit 3f2a9c1d0b8e7f6a5c4d3e2f1a0b9c8d7e6f5a4b --wait
```

```
package: weather 0.7.0, signed with key 41B1052724E3F245
note: the declared source is published in the market's index, shown as declared by you and not verified
uploaded weather 0.7.0: release 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f, state verifying
status: https://market.example.com/api/cli/uploads/0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
state: checking
state: ready
release: 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
plugin: weather 0.7.0
state: ready
Ready to submit: open the market console to submit it for review
checks: passed (high 0, medium 2)
review: uploaded_package
```

Before anything is sent, the package is read with the rules EpicStaff applies at upload (a
package that breaks one is `invalid` and `loc: message` lines, exit `1`), and must carry a
signature that names it (unsigned is exit `2`, with the `sign` command to run). When the package
has an app but no `locks/spa/package-lock.json`, a `warning:` line says the market will block it.

The package goes to the market's `POST /api/cli/uploads` as a streamed multipart body (the
`package` part, and `declared_source` when given). Only
`https://` is spoken; a redirect is never followed; the token goes only to the origin it was
kept for, and is never printed.

| Exit | Meaning |
|---|---|
| `0` | The market accepted the upload (`202`). With `--wait`: the build is ready to submit, in review or published |
| `1` | The market refused it: `refused: <code>: <message>`, plus `try again in <n> seconds` (or `try again after <date>`) when it says so. With `--wait`: the upload failed or was rejected |
| `2` | A wrong call: the address, an unsigned package, a declared source out of its form, no token for the market |
| `3` | With `--wait`: the upload was accepted, but the wait ended before a decision. The timeout passed; the market did not answer 10 times in a row; it refused the status read (an expired or revoked token, say); it reported a state this tool does not know, which is printed; or you stopped it. The last line is the `market upload-status` command to follow it |

The market's refusal codes: `signature_missing`, `signature_invalid`,
`signature_comment_mismatch`, `package_invalid`, `invalid_declared_source` (400);
`key_not_registered`, `key_not_yours`, `key_revoked`, `key_not_for_release` (a development
key), `plugin_id_not_registered`, `uploads_not_allowed` (403); `package_already_uploaded`,
`version_already_published`, `version_spent`, `origin_not_allowed_for_plugin`,
`plugin_claimed_for_uploads` (409);
`upload_too_large` (413); `too_many_uploads` (429). The same package is refused while an earlier
build of it is in progress, ready or in review; after that build failed or was rejected it may be
sent again. A version is spent once a build of it is approved.

## `epicstaff-plugin market upload-status`

Usage: `epicstaff-plugin market upload-status <release_id> --market <url> [--allow-http]`

| Argument | Meaning |
|---|---|
| `<release_id>` | The release id `market upload` printed |
| `--market <url>` | Required. The market it was uploaded to |
| `--allow-http` | As for [`market login`](#epicstaff-plugin-market-login) |

It prints `release:`, `plugin:`, `state:` and, when the market reports them, `failure:`,
`checks:`, `review:` and `published at:` lines, and the `Ready to submit` line for a `ready`
build. The states are `verifying`, `checking`, `ready`, `in_review`, `approved`, `published`,
`failed` and `rejected`. Exit `0` when the market answered,
`1` when it refused (`not_found` for an upload that is not yours), `2` for a wrong call.

## `epicstaff-plugin market key-proof`

Usage: `epicstaff-plugin market key-proof --key <secret key> (--challenge-file <file> | --challenge <text>)`

A market accepts uploads signed only by keys you registered with it, and registering a key takes
a proof that you hold it: the market's console gives you a challenge, you sign it, and paste the
public key and the proof back.

| Argument | Meaning |
|---|---|
| `--key <secret key>` | Required. The unencrypted minisign secret key to register |
| `--challenge-file <file>` | A file holding the challenge |
| `--challenge <text>` | The challenge itself, or `-` to read it from standard input |

```bash
epicstaff-plugin market key-proof --key ~/keys/acme-plugins.key --challenge-file key-proof.challenge
```

A challenge is one line, `market-key-proof origin=<market origin> developer=<your developer id> nonce=<hex>`.
The proof, printed on standard output, is a minisign signature of that line and a line feed,
with the line as its trusted comment, so it is good for that market, that account and that
challenge only. Standard error names the market, the developer id and the key: check they are
yours before you paste, since a proof for another developer id registers your key to their
account. Text that is not a challenge is exit `2`.

To prove a password-protected key, sign with minisign itself:
[Register your signing key](../how-to/upload-to-a-market.md#3-register-your-signing-key-as-a-production-key).

## `epicstaff-plugin dev`

Usage: `epicstaff-plugin dev <source> --runtime-file <file> [--port <port>] [--host <address>] [--no-reload] [--database-url <url>] [--apply-migrations]`

Runs your plugin's backend from its source, on your machine, for an EpicStaff whose plugin
development mode is on. A SuperAdmin then points the installed plugin at it, and EpicStaff sends
the plugin's backend requests there instead of to the plugin node.
[Local development](../how-to/local-development.md#develop-the-backend-on-your-machine) walks
through it.

```bash
epicstaff-plugin dev plugin-samples/weather --runtime-file ~/weather-dev/weather-development-runtime.json --port 8001
epicstaff-plugin dev plugin-samples/weather --runtime-file ~/weather-dev/weather-development-runtime.json --database-url postgresql://weather_app:<password>@127.0.0.1:5433/weather_development --apply-migrations
```

| Argument | Meaning |
|---|---|
| `<source>` | The plugin source directory, with a manifest that has a `backend` section (exit `2` otherwise). A source that breaks the package rules, or whose entrypoint module is not under `backend/src`, is exit `1`, with `loc: message` lines. The source is scanned for secrets as `pack` scans a package: a file that holds an EpicStaff key or a runtime file is exit `2` |
| `--runtime-file <file>` | Required. The development runtime file a SuperAdmin downloaded from the plugin's Development tab. It must lie outside `<source>`, also after following symbolic links (exit `2`: "keep it outside your plugin's source: it holds keys and secret settings"), and be for this plugin: its `plugin.identifier` must be the manifest's `id` (exit `2`). One that cannot be read as a runtime file is exit `1` |
| `--port <port>` | Where the backend listens, 1024–65535. Default `8001` |
| `--host <address>` | The address it listens on: an IP address or `localhost`. Default `127.0.0.1` |
| `--no-reload` | Turn reloading off. By default the backend restarts whenever a file under `<source>/backend/src` changes |
| `--database-url <url>` | A `postgresql://` URL (exit `2` for anything else) of a local database for the backend ([A local database](#a-local-database)). Only for a manifest with a `database` section (exit `2` otherwise). Without it the backend gets no database variables |
| `--apply-migrations` | Apply the plugin's migrations to that database before starting. Needs `--database-url` (exit `2` otherwise) |

| Exit | When |
|---|---|
| `0` | You stopped it (Ctrl-C or SIGTERM) |
| `1` | It could not start: the source or the runtime file is invalid; a package the backend's lock pins is not installed in this environment ("install the backend's lock in this environment", naming the missing ones), uvicorn among them; the database is unsuitable or a migration failed; or uvicorn could not serve, for example because the port is taken |
| `2` | A usage error, above |

### What it runs

It serves your backend exactly as the plugin node composes it, with `epicstaff_plugin.serve`'s
`create_app()`: the health check, then the hook paths, then the gateway-context check, then your
app ([Python SDK](python-sdk.md#epicstaff_pluginserve)). Every request but the health check and
the hook calls needs a gateway context EpicStaff signed, so the backend answers only what comes
through EpicStaff's gateway. uvicorn runs it with one worker, proxy headers ignored, no `Server`
header and lifespan events on. uvicorn is your backend's dependency, not the SDK's: install your
backend's lock in the environment you run `dev` from.

The backend's environment is yours, with these set:

| Variable | Value |
|---|---|
| `PORT` | `--port` |
| `EPICSTAFF_PLUGIN_IDENTIFIER`, `EPICSTAFF_PLUGIN_VERSION`, `EPICSTAFF_PLUGIN_ENTRYPOINT` | From the source's manifest |
| `EPICSTAFF_PLUGIN_RUNTIME_FILE` | The full path of `--runtime-file` |
| `EPICSTAFF_API_URL`, `EPICSTAFF_PUBLIC_URL`, `EPICSTAFF_PLUGIN_PUBLIC_URL` | From the runtime file |
| `PYTHONPATH` | `<source>/backend/src` first |
| `DATABASE_URL`, `EPICSTAFF_PLUGIN_DB_CONNECTIONS` | Only with `--database-url`: the URL, and the manifest's `limits.db_connections`, else 5 |

and `EPICSTAFF_PLUGIN_LISTEN_FD` removed, so the backend binds `--host` and `--port` itself, as
well as `DATABASE_URL` and `EPICSTAFF_PLUGIN_DB_CONNECTIONS` when `--database-url` is not given.
Everything else, proxy variables included, is inherited from your shell.

### What it prints

Once, at start, on standard output:

```
Weather (weather) 0.7.0 from plugin-samples/weather
Installed in EpicStaff: 0.7.0
Backend: http://127.0.0.1:8001
Database: postgresql://weather_app:***@127.0.0.1:5433/weather_development (applied 3 migrations: 001_weather.sql, 002_retention.sql, 003_place_conditions.sql; 0 already applied)

In EpicStaff: Plugins → Weather → Development → Backend port 8001 → Save
Then open http://epicstaff.localhost/plugins/weather

Keys for: Acme (3), Cobalt (5)
Download the file again to the same path after granting another organization or after a suspension.

How this backend differs from the plugin node:
  - no outbound-host allow-list: requests leave through this machine's network
  - the database is the one you pass, not the plugin's (its login role also owns the tables)
  - hooks run on the installed version
  - public paths, settings, access and permissions are the installed version's
```

When they apply, it adds a note under `Installed in EpicStaff` when the source's version is not
the installed one, and at the end: a note when the source's public paths differ from the installed
version's, or the environment's packages from the lock's; a warning when the login role owns
tables that do not FORCE ROW LEVEL SECURITY, so their policies do not apply to this backend
though they do on EpicStaff (it names the tables); a warning when the runtime file's EpicStaff
API address is not on this machine; a warning when the runtime file is in a git work tree and no
ignore rule covers it, so it could be committed (add it to `.gitignore` or keep it outside the
source); a warning when the file can be read by other users; and, on Linux, that the backend must
listen on the Docker bridge address with `--host`. Then uvicorn's
own log follows.

It never prints or logs a key, a secret setting or the runtime file, and shows a database URL with
its password masked.

### A local database

A development backend never reaches the plugin's own database on the deployment. With
`--database-url` it gets a database you run yourself, PostgreSQL 16 or later, set up like the
plugin node sets one up, with two roles:

- a login role `<name>_app`, which owns the database, and so also owns everything your
  migrations create in it;
- a role `<name>_job` that cannot log in, granted to the login role `WITH INHERIT FALSE, SET
  TRUE`, so the SDK's `job_transaction` can switch to it.

`dev` refuses a database whose roles are set up otherwise, and a login role that is a superuser
or may bypass row-level security ("row-level security would not apply as on EpicStaff"), and
prints the SQL that creates suitable roles and the database. A database URL without a password
works: libpq then reads `PGPASSWORD` or `~/.pgpass`, which keeps the password out of `ps` and your
shell history. [A database for the development
backend](../how-to/local-development.md#a-database-for-the-development-backend) shows it.

With `--apply-migrations`, it applies the files of `<source>/database/migrations/` as the node
does: in name order, each in a transaction of its own, with the role placeholders replaced by
the quoted role names, `${owner_role}` and `${app_role}` by the login role and `${job_role}` by
the job role. It records them in the same ledger, `_epicstaff.migrations`: a file applied with
the same content is skipped, and one whose content changed after it was applied is refused,
naming the file. A failing file is rolled back alone and stops the run, with
`<name> line <n>: [<SQLSTATE>] <message>`. It uses psycopg 3, from the same environment, and says
how to install it when it is missing (exit `1`).
