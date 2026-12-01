# Upload a plugin to a market

A market service can take a package you built and signed yourself, App Store Connect style. You
upload it from the command line or the market's console, and it becomes a **build**. The market
verifies it and runs its checks, and you submit a build that passed for review. A person at the
market approves or rejects it, and an approved build is published, re-signed with the market's
own key. This guide goes from your invitation to a published version. To build a market folder
of your own instead, see [Publish a market](publish-a-market.md).

What the market does with your upload:

- it accepts it only when the plugin id is registered to you and the package is signed by a
  **production** signing key registered with your account there;
- it verifies the package and runs its automatic checks. The build and its results are visible
  only to you until you submit it;
- a person reviews every submitted build, with what it asks for and what changed since your
  last version;
- it publishes the package signed with the market's key. EpicStaff deployments trust the
  market's key, never yours, and your signature is not published;
- EpicStaff shows the version as "Built by the developer"
  ([Who built a version](../reference/market-protocol.md#who-built-a-version)).

## Before you start

- **An account.** Developer accounts are by invitation: a market administrator creates yours
  with your e-mail address and display name and sends you a one-time setup link, valid for 48
  hours. Open it, choose a password, then sign in to the market's console with your e-mail
  address and password. If the market requires two-factor sign-in, the console asks you to set
  it up first. A link that expired or got lost: ask the administrator for a new one.
- **Your password at hand.** Registering a signing key and creating a token both ask for your
  password again, and for a code from your authenticator app when two-factor sign-in is on.
- Get `epicstaff-plugin` ([Get the command-line tool](sign-and-package.md#get-the-command-line-tool)).

## 1. Register the plugin id

In the console, open **My plugins** and choose **Register a plugin id**. Enter the `id` from
your plugin's `manifest.json`. Ids are first come, first served: once registered, the id is
yours, and nobody else can upload a plugin with it. You can register up to 25 ids.

The market refuses an upload whose manifest id is not registered to you
(`plugin_id_not_registered`).

## 2. Create a signing key

```bash
epicstaff-plugin keygen --out ~/keys/acme-plugins
```

`keygen` writes an unencrypted key, which `epicstaff-plugin` signs with. A password-protected key
is safer on a shared machine: create it with `minisign -G -p ~/keys/acme-plugins.pub -s
~/keys/acme-plugins.key` and sign with minisign itself, as the steps below show. Keep the secret
key to yourself; the market only ever sees the public key.

## 3. Register your signing key as a production key

In the market's console, open your signing keys and choose **Register key**. Choose the purpose
**Production**: only builds signed with a production key can be uploaded and submitted. A
**Development** key is for your own testing; the market refuses an upload signed with it
(`key_not_for_release`). The purpose is fixed when you register the key; to change it, register
a new key.

The console gives you a challenge, one line such as:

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
`~/keys/acme-plugins.pub`) and the proof into the console, and confirm with your password (and a
code when two-factor sign-in is on).

With a password-protected key, sign the challenge with minisign, with the challenge line as the
trusted comment. The file must hold the line and one line feed:

```bash
printf '%s\n' '<challenge>' > key-proof.challenge
minisign -S -s ~/keys/acme-plugins.key -m key-proof.challenge -t "$(cat key-proof.challenge)"
```

and paste the content of `key-proof.challenge.minisig` as the proof.

A key belongs to one account in a market. You may register up to 5 keys, so you can bring in a
new key before you revoke the old one.

## 4. Create a token and log in

Skip this step if you upload only from the console ([Upload in the
console](#upload-in-the-console)).

In the console, open your tokens and create one: a label (such as the machine it is for) and how
long it lasts, up to a year. Confirm with your password (and a code when two-factor sign-in is
on). The token, `esm_dt_...`, is shown once. It can upload builds and read their status, and
nothing else: it cannot submit a build for review.

```bash
epicstaff-plugin market login --market https://market.example.com
```

`login` asks for the token without echoing it, checks it with the market, and keeps it for that
market only, in a file only you can read
([Where the token is kept](../reference/cli.md#epicstaff-plugin-market-login)). It prints the
account the token belongs to, as `display name <e-mail>`.

## 5. Pack and sign

Pack and validate the plugin as for any package ([Sign and package a
plugin](sign-and-package.md)), signing it with your production key:

```bash
epicstaff-plugin pack weather --spa-dir weather/spa/dist --key ~/keys/acme-plugins.key --out weather-0.7.0.esplugin
```

**The app's lock.** A package with a single-page app holds the built app, not its dependencies,
so the market checks them against the app's `package-lock.json`. `pack` puts it inside the
package, at `locks/spa/package-lock.json`, so your signature covers it. It takes
`weather/spa/package-lock.json`, then `package-lock.json` beside the `--spa-dir` folder, or the
file you give with `--spa-lock`. When it finds none it warns, and the package still packs, but
the market blocks a single-page app without its lock. EpicStaff never serves the lock: only
`spa/` is published as the app.

With a password-protected key, pack without `--key` and sign with minisign
([Sign or re-sign](sign-and-package.md#4-sign-or-re-sign)).

## 6. Upload

```bash
epicstaff-plugin market upload weather-0.7.0.esplugin --market https://market.example.com --wait
```

Before sending anything, the command checks the package with EpicStaff's upload rules, refuses an
unsigned one, prints the key id that signed it, and warns when a package with a single-page app
holds no `locks/spa/package-lock.json`.

**A declared source.** `--repository <url> --commit <commit>` tell the market and its users where
you built from. The market does not fetch or check it, and **it is published in the market's
index**, shown as "declared by the developer, not verified". Leave it out for a private
repository you do not want to name.

```
package: weather 0.7.0, signed with key 41B1052724E3F245
uploaded weather 0.7.0: release 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f, state verifying
status: https://market.example.com/api/cli/uploads/0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
state: checking
state: ready
release: 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
plugin: weather 0.7.0
state: ready
Ready to submit: open the market console to submit it for review
checks: pass
```

A refusal is printed as `refused: <code>: <message>`, exit `1`. The common ones:

| Code | What to do |
|---|---|
| `plugin_id_not_registered` | Register the manifest's id in the console ([step 1](#1-register-the-plugin-id)). An id registered to someone else cannot be used |
| `key_not_registered`, `key_not_yours`, `key_revoked` | Sign with a key registered to your account, and still active |
| `key_not_for_release` | The key is a development key: sign with a production key |
| `signature_invalid`, `signature_comment_mismatch` | The package changed after it was signed, or the signature is another package's: sign it again |
| `package_already_uploaded` | The same package is already a build in progress, ready, or in review. A package whose build failed or was rejected may be sent again |
| `version_already_published`, `version_spent` | That version was approved or published, or is not above the published one: raise the version |
| `uploads_not_allowed`, `origin_not_allowed_for_plugin` | The market, or this plugin, does not take uploads now |
| `too_many_uploads` | Wait the time it says, or for your uploads in progress to finish |

### Upload in the console

Instead of the command line, open the plugin in **My plugins**, go to **Builds**, and choose
**Upload a build**: pick the signed `.esplugin` file and, optionally, a declared source. The
market applies exactly the same rules as to a command-line upload, and the same refusals.

## 7. Follow the checks

With `--wait`, the command asks for the build's state every 5 seconds, backing off to 30, until
it is ready to submit, failed or rejected (exit `0` when ready, `1` when failed or rejected). It
gives up after 30 minutes (`--wait-timeout` changes that), when the market stops answering, or on
a state it does not know, with exit `3`: the build goes on, so check it later with
`upload-status`. Without `--wait`, or later:

```bash
epicstaff-plugin market upload-status 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f --market https://market.example.com
```

| State | Meaning |
|---|---|
| `verifying` | The market is checking the package and its signature again |
| `checking` | The automatic checks run |
| `ready` | The checks passed: submit it for review in the console |
| `in_review` | Submitted; a person at the market reviews it, and `review:` lists why |
| `approved`, `published` | Approved, then published in the market's index |
| `failed` | Refused by the verification or the checks; `failure:` says why. Fix it and upload a new build |
| `rejected` | Refused by the reviewer. Final: upload a new build |

The console's **Builds** list shows the same, with the findings of each check, grouped by
version.

## 8. Submit for review

In the console, open the plugin's **Builds**, pick a build that is ready, and choose **Submit
for review**. Only you can submit, and only from the console: a token cannot. One build per
plugin can be in review at a time.

- **Withdraw** takes a build out of review before a decision; it is ready again, and you may
  submit it, or another build, later.
- **Approved** builds are published automatically.
- **Rejected** builds stay rejected: fix what the reviewer says and upload a new build.

Several builds of one version may exist at once, for example after a failed check. A version is
taken only when one of its builds is approved: from then on no other build of that version can
be submitted, so raise the version for the next one.

## Upload from CI

Create a token for CI, keep it as a secret, and pass it in `EPICSTAFF_MARKET_TOKEN`: it is used
instead of a kept token and never written to disk. Sign in CI only with a key kept as a secret
too, or sign on your machine and upload the signed package. Submitting the build stays a step
in the console.

```bash
EPICSTAFF_MARKET_TOKEN="$MARKET_TOKEN" epicstaff-plugin market upload weather-0.7.0.esplugin --market https://market.example.com
```

## When a key or a token leaks

- **A token:** revoke it in the console; it stops working at once. A token alone can only upload
  builds signed by your production keys, and cannot submit them, so it cannot publish anything.
- **A key:** revoke it in the console. Builds signed by it can no longer be submitted or
  approved, and new uploads are refused. Versions already published stay; ask the market to
  revoke them if they must go. Register a new production key
  ([step 3](#3-register-your-signing-key-as-a-production-key)).

`market logout --market <url>` forgets the token kept on this machine; it does not revoke it.
