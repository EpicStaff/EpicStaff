# Upload a plugin to a market

A market service can take a package you built and signed yourself, App Store Connect style. You
upload it from the command line or the market's console, and it becomes a **build**. The market
verifies it and runs its checks. You make a **version**, choose a build that passed for it, and
submit the version for review. A person at the market approves or rejects it, and an approved
version is published, its build re-signed with the market's own key. This guide goes from your
invitation to a published version, all from the command line; every step can be done in the
console instead. To build a market folder of your own, see [Publish a market](publish-a-market.md).

**Versions and builds.** A version, such as `2.1.0`, is what EpicStaff users see in the Store and
install: its name, its What's new, the permissions it asks for. A build is one upload of that
version's package. The market numbers the builds of each version as they arrive, `2.1.0 (1)`,
`2.1.0 (2)`, and so on, and the number is yours alone: it never appears in the Store or the
package. A build that fails its checks costs nothing: it stays in your list as failed, and you
upload a fixed build of the same version. When a build is ready, the version chooses it, and you
submit the version. Packages `2.1.0+linux` and `2.1.0+arm` are both builds of version `2.1.0`.

What the market does with your upload:

- it accepts it only when the plugin id is registered to you and the package is signed by a
  **production** signing key registered with your account there;
- it verifies the package and runs its automatic checks. The build and its results are visible
  only to you until you submit a version with it;
- a person reviews every submitted version, with what its build asks for, its What's new, and
  what changed since your last version;
- it publishes the package signed with the market's key. EpicStaff deployments trust the
  market's key, never yours, and your signature is not published;
- EpicStaff shows the version as "Built by the developer"
  ([Who built a version](../reference/market-protocol.md#who-built-a-version)).

## Before you start

- **An invitation.** Developer accounts are by invitation: a market administrator creates yours
  with your e-mail address and display name and sends you a one-time setup link, valid for 48
  hours. A link that expired or got lost: ask the administrator for a new one.
- **A terminal.** Your password and two-factor codes are asked at the terminal, never taken from
  an option, an environment variable or standard input
  ([Human-only actions](../reference/cli.md#human-only-actions-and-confirmations)).
- Get `epicstaff-plugin` ([Get the command-line tool](sign-and-package.md#get-the-command-line-tool)).

## 1. Set up your account and sign in

Set your password from the setup link (or open the link in a browser):

```bash
epicstaff-plugin market account setup
```

It asks for the link (`https://market.example.com/setup#...`), names the account it is for, asks
for the new password twice, and sets it. The link may be given as the argument instead; asked
for, it stays out of your shell history. Then sign in:

```bash
epicstaff-plugin market login --market https://market.example.com --email alice@example.com
```

`login` asks for your password and, when two-factor sign-in is on, a code from your
authenticator app. It keeps a **CLI session** for that market in a file only you can read
([Credentials and profiles](../reference/cli.md#credentials-and-profiles)). The session lasts
12 hours (the market may set otherwise) and is never refreshed: run `login` again when a command
exits `4`. The first market you sign in to becomes the default, so later commands need no
`--market`.

If the market requires two-factor sign-in, only your account's commands work until you set it
up. It shows the secret and the recovery codes on the terminal only:

```bash
epicstaff-plugin market account two-factor enable
```

`market account sessions list` shows your CLI sessions; `market account sessions end --all` ends
them, and `market logout` ends the one on this machine.

## 2. Register the plugin id

```bash
epicstaff-plugin market dev plugin-ids register weather
```

Use the `id` from your plugin's `manifest.json`. Ids are first come, first served: once
registered, the id is yours, and nobody else can upload a plugin with it. You can register up to
100 ids; a plugin you removed does not count. The market refuses an upload whose manifest id is not registered to you
(`plugin_id_not_registered`). In the console: **My plugins**, **Register a plugin id**.

## 3. Create a signing key

```bash
epicstaff-plugin keygen --out ~/keys/acme-plugins
```

`keygen` writes an unencrypted key, which `epicstaff-plugin` signs with. A password-protected key
is safer on a shared machine: create it with `minisign -G -p ~/keys/acme-plugins.pub -s
~/keys/acme-plugins.key` and sign with minisign itself, as the steps below show. Keep the secret
key to yourself; the market only ever sees the public key.

## 4. Register your signing key as a production key

```bash
epicstaff-plugin market dev keys register --key ~/keys/acme-plugins.key --purpose production --label laptop
```

It asks the market for a key-proof challenge, checks that the challenge names this market, signs
it with your secret key, and registers the public key with the proof, asking for your password
(and a code when two-factor sign-in is on). Nothing needs pasting.

Only builds signed with a **production** key can be uploaded and submitted. A **development** key
is for your own testing; the market refuses an upload signed with it (`key_not_for_release`). The
purpose is fixed when you register the key; to change it, register a new key. A key belongs to
one account in a market, and you may register up to 5, so you can bring in a new key before you
revoke the old one (`market dev keys revoke <id>`).

**A password-protected key, or the console.** In the console, open your signing keys and choose
**Register key** with the purpose **Production**. The console gives you a challenge, one line
such as:

```
market-key-proof origin=https://market.example.com developer=0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f nonce=5f0c8e2a9b7d4c1e3f6a8b0d2c4e6f81a3b5c7d9e1f20416283a4c5e6f708192
```

It is valid for 10 minutes and once. Save it, exactly as shown, as `key-proof.challenge` and
sign it:

```bash
epicstaff-plugin market dev keys proof --key ~/keys/acme-plugins.key --challenge-file key-proof.challenge
```

The proof is printed on standard output; standard error names the market, the developer id and
your key. **Check that the market and the developer id are yours**: a proof registers your key
to the account the challenge names. With a password-protected key, sign with minisign, with the
challenge line as the trusted comment; the file must hold the line and one line feed:

```bash
printf '%s\n' '<challenge>' > key-proof.challenge
minisign -S -s ~/keys/acme-plugins.key -m key-proof.challenge -t "$(cat key-proof.challenge)"
```

Paste the public key (the last line of `~/keys/acme-plugins.pub`) and the proof (the
`.minisig` file's content, or the `proof` command's output) into the console, and confirm with
your password (and a code when two-factor sign-in is on).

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
epicstaff-plugin market dev upload weather-0.7.0.esplugin --wait
```

Before sending anything, the command checks the package with EpicStaff's upload rules, refuses an
unsigned one, prints the key id that signed it, and warns when a package with a single-page app
holds no `locks/spa/package-lock.json`.

**A declared source.** `--repository <url> --commit <commit>` tell the market and its users where
you built from. The market does not fetch or check it, and **it is published in the market's
index**, shown as "declared by the developer, not verified". Leave it out for a private
repository you do not want to name.

In a terminal the package's upload is a progress bar, and `--wait` one line that moves along
the build's steps, with the time spent in the current one:

```
✓ Uploaded  38.1 MB in 18s
✓ Uploaded ─── ✓ Verifying ─── ⠹ Checking 2m 10s ─── ○ Ready
```

In a pipe, in CI or with `--no-input` (and with `TERM=dumb`) the command prints plain lines
instead, as below; with `--json` standard error carries the same progress as
[events](../reference/cli.md#progress-events). `NO_COLOR` turns the colours off; a terminal that is not UTF-8 gets
ASCII symbols. Either way, a decided build ends with the same status lines, then its verdict:

```
package: weather 0.7.0, signed with key 41B1052724E3F245
uploaded weather 0.7.0: release 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f, state verifying
status: https://market.example.com/api/cli/uploads/0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
state: checking
state: ready
release: 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
plugin: weather 0.7.0 (1)
state: ready
checks: pass
✓ Ready for a version · checks passed under check policy v2
  Findings: 0 blocking · 23 reported  (static analysis 17 · licences 6)
  Next: epicstaff-plugin market dev versions create weather 0.7.0 --build 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
  Details: https://market.example.com/plugins/weather/builds/0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f?tab=checks
```

The lines from `release:` to `checks:` go to standard output, every other one to standard error,
so a script reading standard output gets what it always did (`(1)` after the version is the
build's number, from a market that numbers builds); `--json` prints only its JSON
document there, and no verdict.

A refusal is printed as `epicstaff-plugin: <code>: <message>`, exit `1`. The common ones:

| Code | What to do |
|---|---|
| `plugin_id_not_registered` | Register the manifest's id ([step 2](#2-register-the-plugin-id)). An id registered to someone else cannot be used |
| `key_not_registered`, `key_not_yours`, `key_revoked` | Sign with a key registered to your account, and still active |
| `key_not_for_release` | The key is a development key: sign with a production key |
| `signature_invalid`, `signature_comment_mismatch` | The package changed after it was signed, or the signature is another package's: sign it again |
| `package_already_uploaded` | The same package is already a build in progress, ready, or in review. A package whose build failed or was rejected may be sent again |
| `version_already_published`, `version_spent` | That version was approved or published, or is not above the published one: raise the version |
| `uploads_not_allowed`, `origin_not_allowed_for_plugin` | The market, or this plugin, does not take uploads now |
| `too_many_uploads` | Exit `7`: wait the time it says, or for your uploads in progress to finish |

**In the console** instead: open the plugin in **My plugins**, go to **Builds**, and choose
**Upload a build**. The market applies exactly the same rules and refusals.

## 7. Follow the checks

With `--wait`, the command asks for the build's state every 5 seconds, backing off to 30, until
it is ready for a version, failed or rejected (exit `0` when ready, `1` when failed or rejected). It
gives up after 30 minutes (`--wait-timeout` changes that), when the market stops answering, or on
a state it does not know, with exit `3`: the build goes on, so check it later.

The verdict a decided build ends with says what happened and what to do next. *Checks reduced*
appears when the market's check policy let some checks report only or skipped them. A failure
reads, for example:

```
✗ Check failed · 68 blocking findings
  Blocking: static analysis 60 · hidden code 8
  Fix and upload a new build. Details: https://market.example.com/plugins/weather/builds/0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f?tab=checks
```

`✗ Failed` with the market's reason means the package was refused before its checks ran. Without
`--wait`, or later:

```bash
epicstaff-plugin market dev builds status 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
epicstaff-plugin market dev builds findings 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f --blocking
epicstaff-plugin market dev builds log 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
```

| State | Meaning |
|---|---|
| `verifying` | The market is checking the package and its signature again |
| `checking` | The automatic checks run |
| `ready` | The checks passed: a version may choose it |
| `in_review` | Its version was submitted; a person at the market reviews it, and `review:` lists why |
| `approved`, `published` | Approved, then published in the market's index |
| `failed` | Refused by the verification or the checks; `failure:` says why. Fix it and upload a new build of the same version |
| `rejected` | Refused by the reviewer. It stays in the list as a record; its version is a draft again |

`market dev builds list weather` lists a plugin's builds with their numbers (`NUMBER`) and the
version that chose each (`USED BY`); the console's **Builds** tab shows the same, with the
findings of each check.

## 8. Make a version and submit it

Make the version with the ready build, and say what is new for its users:

```bash
epicstaff-plugin market dev versions create weather 0.7.0 --build 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f --whats-new "Hourly forecasts."
epicstaff-plugin market dev versions submit weather 0.7.0
```

A version's name is a version number without `+build`, newer than every version approved or
published already. A draft version can change until you submit it:

- `versions set weather 0.7.0 --build <id>` chooses another ready build of 0.7.0 (`--no-build`
  clears it), and `--whats-new` or `--whats-new-file` replaces What's new. What's new is shown in
  the Store as the version's changelog, as it was when you submitted;
- `versions rename weather 0.7.0 0.7.1` renames it. A build of 0.7.0 is no build of 0.7.1, so its
  choice is cleared: upload a 0.7.1 build and choose it;
- `versions delete weather 0.7.0` deletes it; its builds stay.

`versions list weather` lists the versions, those in progress first, and `versions show weather
0.7.0` shows one. Every change names the version's revision, read from the market first; give
`--revision` to refuse the change when the version changed since you looked
(`revision_conflict`).

A plugin has one unreleased version at a time: a draft, a version in review, an approved one
being published, or a rejected one. Creating another is `unreleased_version_exists`, and the
message names the version there is: submit it, or delete it, first. A version revoked before it
was published, or one that can never be published (`cannot_be_published`: the key that signed
its build was revoked since), is final and does not count.

**The Store page goes with the version.** Edit your plugin's Store page and save it as a draft
(`market dev listing draft weather --file page.json`, or the console's **Store page** tab):
`versions submit` sends the draft to review with the version, and the reviewer decides both
together. A version may go with no page change; a page draft with no version waits for the next
one, and a change to a released plugin's page needs a new version. `listing submit` no longer
sends a page on its own (`page_goes_with_version`). `versions submit` and `versions show` say in
a `Store page:` note which page change goes, or went, with the version.

What happens to a submitted version:

- One version per plugin can be in review at a time. `versions withdraw weather 0.7.0` takes it
  out of review before a decision: it is a draft again.
- **Approved** versions are published automatically, with their Store page change; released
  versions can no longer change, except for their
  [deprecation](../reference/cli.md#epicstaff-plugin-market-dev-versions-deprecate).
- **Rejected** versions show the reviewer's reason and are drafts again, and so is their Store
  page change: fix the build or the page, choose the build, and submit the same version again.

Your CLI session does all this, and so does a token with `builds:write` and `plugins:read`
(the commands read the version's revision, and `versions list` the versions, with
`plugins:read`).

**Before versions.** `market dev builds submit <id>` and `market dev builds withdraw <id>` still
work, as a shortcut: submitting a build makes (or uses) the draft version of its number, chooses
the build and submits the version. They are deprecated: they print a note pointing at `versions
submit` and `versions withdraw`. A market older than versions answers the `versions` commands
with `versions_unsupported`; use `builds submit` there.

## Upload from CI

Create a token for CI with only what it needs, keep it as a secret, and pass it in
`EPICSTAFF_MARKET_TOKEN`: it is used instead of a kept credential and never written to disk.

```bash
epicstaff-plugin market dev tokens create --label ci --days 90 --scope builds:write --scope plugins:read --plugin weather
EPICSTAFF_MARKET_TOKEN="$MARKET_TOKEN" epicstaff-plugin market dev upload weather-0.7.0.esplugin --market https://market.example.com --wait --json
```

`tokens create` asks for your password and code, and prints the token once. With
`builds:write` and `plugins:read` the token uploads, reads its builds, makes versions and
submits them; `--plugin` keeps it to the
plugins you name. Sign in CI only with a key kept as a secret too, or sign on your machine and
upload the signed package. See [Drive a market from an agent or
CI](drive-a-market-from-an-agent.md) for scopes, `--json` and exit codes.

## Remove a plugin

```bash
epicstaff-plugin market dev plugins remove weather
```

You type the plugin's id again, then your password and a two-factor code: removing a plugin
from the CLI needs two-factor sign-in on (`market account two-factor enable`), and a token can
never remove a plugin, nor ask for it. The plugin leaves the Store at once, as a blocked plugin does: EpicStaff deployments that
installed it keep the version they have, get no more updates of it, and still get its
revocations. You no longer see it, and the market takes no more uploads to its id, which stays
yours and still counts toward your limit of plugin ids (`market dev plugin-ids list` says how
many you hold). The market keeps everything; only a market administrator can restore the plugin.

The market refuses while a version is in review (`version_in_review`: withdraw it first) or a
change of the Store page is (`page_in_review`: wait for the review). An unsent Store page draft
is discarded. In the console: the plugin's **Store page** tab, **Distribution and removal**,
**Remove Plugin…**.

## When a key, a token or a session leaks

- **A token:** `market dev tokens revoke <id>` (or the console); it stops working at once. A
  token never manages keys or tokens, and a submitted build still needs a person at the market to
  approve it.
- **A CLI session:** `market account sessions end --all` ends every one of them, this machine's
  too. Changing your password ends your other sessions.
- **A key:** `market dev keys revoke <id>` (or the console). Builds signed by it can no longer be
  submitted or approved, and new uploads are refused. Versions already published stay; ask the
  market to revoke them if they must go. Register a new production key
  ([step 4](#4-register-your-signing-key-as-a-production-key)).

`market logout` ends the CLI session kept on this machine. For a kept token it only forgets it:
revoke it too.
