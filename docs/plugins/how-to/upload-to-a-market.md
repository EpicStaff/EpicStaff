# Upload a plugin to a market

A market service can take a package you built and signed yourself, App Store Connect style: you
upload it from the command line, the market checks it, a person at the market reviews it, and the
market publishes it re-signed with its own key. This guide goes from a new key to a published
version. To build a market folder of your own instead, see [Publish a market](publish-a-market.md).

What the market does with your upload:

- it accepts it only when it is signed by a key you registered with your account there;
- it runs its automatic checks on the package, and a person reviews every upload, with what it
  asks for and what changed since your last version;
- it publishes the package signed with the market's key. EpicStaff deployments trust the
  market's key, never yours, and your signature is not published;
- EpicStaff shows the version as "Built by the developer"
  ([Who built a version](../reference/market-protocol.md#who-built-a-version)).

## Before you start

- The market must accept uploads. Its administrator chooses whether it takes packages built from
  source, uploads, or both, and may narrow that for one plugin; `market login` tells you when it
  does not.
- Sign in to the market's console with your Git host account. Registering a key and creating a
  token both need a sign-in from the last 30 minutes.
- Get `epicstaff-plugin` ([Get the command-line tool](sign-and-package.md#get-the-command-line-tool)).

## 1. Create a signing key

```bash
epicstaff-plugin keygen --out ~/keys/acme-plugins
```

`keygen` writes an unencrypted key, which `epicstaff-plugin` signs with. A password-protected key
is safer on a shared machine: create it with `minisign -G -p ~/keys/acme-plugins.pub -s
~/keys/acme-plugins.key` and sign with minisign itself, as the steps below show. Keep the secret
key to yourself; the market only ever sees the public key.

## 2. Register your signing key

In the market's console, open your keys and choose **Register key**. The console gives you a
challenge, one line such as:

```
market-key-proof origin=https://market.example.com developer=0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f nonce=5f0c8e2a9b7d4c1e3f6a8b0d2c4e6f81a3b5c7d9e1f20416283a4c5e6f708192
```

It is valid for 10 minutes and once. Save it, exactly as shown, as `key-proof.challenge` and
sign it:

```bash
epicstaff-plugin market key-proof --key ~/keys/acme-plugins.key --challenge-file key-proof.challenge
```

The proof is printed on standard output; standard error names the market, the developer id and
your key. **Check that the market and the developer id are yours**: a proof registers your key
to the account the challenge names. Paste the public key (the last line of
`~/keys/acme-plugins.pub`) and the proof into the console.

With a password-protected key, sign the challenge with minisign, with the challenge line as the
trusted comment. The file must hold the line and one line feed:

```bash
printf '%s\n' '<challenge>' > key-proof.challenge
minisign -S -s ~/keys/acme-plugins.key -m key-proof.challenge -t "$(cat key-proof.challenge)"
```

and paste the content of `key-proof.challenge.minisig` as the proof.

A key belongs to one account in a market. You may register up to 5 keys, so you can bring in a
new key before you revoke the old one.

## 3. Create a token and log in

In the console, open your tokens and create one: a label (such as the machine it is for) and how
long it lasts, up to a year. The token, `esm_dt_...`, is shown once. It can upload packages and
read their status, and nothing else.

```bash
epicstaff-plugin market login --market https://market.example.com
```

`login` asks for the token without echoing it, checks it with the market, and keeps it for that
market only, in a file only you can read
([Where the token is kept](../reference/cli.md#epicstaff-plugin-market-login)).

## 4. Pack and sign

Pack and validate the plugin as for any package ([Sign and package a
plugin](sign-and-package.md)), signing it with the key you registered:

```bash
epicstaff-plugin pack weather --spa-dir weather/spa/dist --key ~/keys/acme-plugins.key --out weather-0.7.0.esplugin
```

With a password-protected key, pack without `--key` and sign with minisign
([Sign or re-sign](sign-and-package.md#4-sign-or-re-sign)).

## 5. Upload

From your plugin's directory, so that `spa/package-lock.json` is found:

```bash
epicstaff-plugin market upload weather-0.7.0.esplugin --market https://market.example.com --wait
```

Before sending anything, the command checks the package with EpicStaff's upload rules, refuses an
unsigned one, and prints the key id that signed it. Then:

- **The app's lock.** A package with a single-page app holds the built app, not its
  dependencies, so the market checks them against the app's `package-lock.json`, sent next to
  the package as the declared lock. It takes `./spa/package-lock.json`, or the file you give with
  `--spa-lock`. Without it, the market blocks the upload.
- **A declared source.** `--repository <url> --commit <commit>` tell the market and its users
  where you built from. The market does not fetch or check it, and **it is published in the
  market's index**, shown as "declared by the developer, not verified". Leave it out for a
  private repository you do not want to name.

```
package: weather 0.7.0, signed with key 41B1052724E3F245
note: sending ./spa/package-lock.json as the single-page app's declared lock
uploaded weather 0.7.0: release 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f, state verifying
status: https://market.example.com/api/cli/uploads/0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
state: checking
state: in_review
```

A refusal is printed as `refused: <code>: <message>`, exit `1`. The common ones:

| Code | What to do |
|---|---|
| `key_not_registered`, `key_not_yours`, `key_revoked` | Sign with a key registered to your account, and still active |
| `signature_invalid`, `signature_comment_mismatch` | The package changed after it was signed, or the signature is another package's: sign it again |
| `package_already_uploaded` | A package is accepted once, whatever came of it. Raise the version and pack again |
| `version_already_published`, `version_spent` | That version is taken, or an earlier upload used it: raise the version |
| `uploads_not_allowed`, `origin_not_allowed_for_plugin` | The market, or this plugin, does not take uploads now |
| `too_many_uploads` | Wait the time it says, or for your uploads in progress to finish |

## 6. Follow the review

With `--wait`, the command asks for the upload's state every 5 seconds, backing off to 30, until
it is in review, published, failed or rejected (exit `0` for the first two, `1` for the others).
It gives up after 30 minutes (`--wait-timeout` changes that), when the market stops answering, or
on a state it does not know, with exit `3`: the upload goes on, so check it later with
`upload-status`. Without `--wait`, or later:

```bash
epicstaff-plugin market upload-status 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f --market https://market.example.com
```

| State | Meaning |
|---|---|
| `verifying` | The market is checking the package and its signature again |
| `checking` | The automatic checks run |
| `in_review` | A person at the market reviews it; `review:` lists why |
| `approved`, `published` | Approved, then published in the market's index |
| `failed` | Refused by the verification or the checks; `failure:` says why |
| `rejected` | Refused by the reviewer |

The console shows the same, with the findings of each check.

## Upload from CI

Create a token for CI, keep it as a secret, and pass it in `EPICSTAFF_MARKET_TOKEN`: it is used
instead of a kept token and never written to disk. Sign in CI only with a key kept as a secret
too, or sign on your machine and upload the signed package.

```bash
EPICSTAFF_MARKET_TOKEN="$MARKET_TOKEN" epicstaff-plugin market upload weather-0.7.0.esplugin --market https://market.example.com
```

## When a key or a token leaks

- **A token:** revoke it in the console; it stops working at once. A token alone can only upload
  packages signed by your keys, and a package is accepted once, so it cannot publish anything new.
- **A key:** revoke it in the console. Uploads signed by it in progress can no longer be approved,
  and new ones are refused. Versions already published stay; ask the market to revoke them if
  they must go. Register a new key ([step 2](#2-register-your-signing-key)).
- To make sure no upload can ever publish one of your plugins, restrict it to source builds in the
  console: the market then refuses every upload for it.

`market logout --market <url>` forgets the token kept on this machine; it does not revoke it.
