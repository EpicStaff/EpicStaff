# Command-line tool (`epicstaff-store`)

`epicstaff-store` checks, packs and signs plugins, runs a plugin's backend on your machine
against a local EpicStaff, builds a plugin market, and works with a market service as a developer
or an administrator. It is its own package, `epicstaff-store`, built on the
[Python SDK](python-sdk.md), in the EpicStaff repository at `src/store_cli` (Python 3.12 or 3.13),
and is not on an index yet:
[Get the tools](../README.md#get-the-tools) says how to get it.

From an EpicStaff checkout, run it through [uv](https://docs.astral.sh/uv/) without installing
anything:

```bash
uv run --frozen --project src/store_cli epicstaff-store --help
```

or install it once with `uv tool install ./src/store_cli` and call `epicstaff-store` directly.
`epicstaff-store dev` is the exception: it imports your backend, so it runs from your plugin's
own virtual environment, where your backend's lock is installed
([Develop the backend on your machine](../how-to/local-development.md#develop-the-backend-on-your-machine)).

| Command | What it does |
|---|---|
| [`validate`](#epicstaff-store-validate) | Checks a source directory or a built package against the rules EpicStaff applies at upload |
| [`pack`](#epicstaff-store-pack) | Builds a deterministic `.esplugin` package, with the backend's wheels, signed or not |
| [`keygen`](#epicstaff-store-keygen) | Creates a signing key pair |
| [`sign`](#epicstaff-store-sign) | Adds or replaces a package's signature |
| [`verify`](#epicstaff-store-verify) | Says whether a package installs as Trusted or Untrusted |
| [`schema`](#epicstaff-store-schema) | Writes the manifest's JSON Schema |
| [`market init`](#epicstaff-store-market-init) | Creates a market folder signed with your key |
| [`market add`](#epicstaff-store-market-add) | Publishes a package in a market, re-signed with the market's key |
| [`market listing`](#epicstaff-store-market-listing) | Sets what the Store shows about a listed plugin: description, links, icon and screenshots |
| [`market revoke`](#epicstaff-store-market-revoke) | Pulls back versions of a plugin: EpicStaff refuses to install them and warns where they are installed |
| [`market set-access`](#epicstaff-store-market-set-access) | Says in `market.json` whether the market's host asks for a read token |
| [`market rotate-key`](#epicstaff-store-market-rotate-key) | Announces a new signing key, endorsed by the current one |
| [`market finish-rotation`](#epicstaff-store-market-finish-rotation) | Switches to the announced key: re-signs packages and files with it and drops the old key |
| [`market check`](#epicstaff-store-market-check) | Checks a market folder as EpicStaff would, packages and images included |
| [`market schema`](#epicstaff-store-market-schema) | Writes the JSON Schemas of the market files |
| [`market login`](#epicstaff-store-market-login) | Signs in to a market service with your password and code (a CLI session), or keeps an API token for it |
| [`market logout`](#epicstaff-store-market-logout) | Ends the CLI session on the market and forgets it, or forgets a token |
| [`market whoami`](#epicstaff-store-market-whoami) | Asks the market who the credential belongs to and what it may do |
| [`market profiles`](#epicstaff-store-market-profiles) | Lists the markets and profiles kept on this machine |
| [`market account ...`](#market-service-commands) | Your own account on a market service: setup, password, display name, two-factor sign-in, CLI sessions, pending actions |
| [`market dev ...`](#market-service-commands) | A developer's plugins, uploads and builds, signing keys, tokens and Store pages on a market service |
| [`market admin ...`](#market-service-commands) | An administrator's reviews, moderation, developers, administrators, Store pages, policy, market access and tokens |
| [`dev`](#epicstaff-store-dev) | Runs your plugin's backend on your machine, for an EpicStaff in development mode |
| [`describe`](#epicstaff-store-describe) | Describes every command for an agent, or prints the guide for agents |

Run with no command at a terminal, `epicstaff-store` opens a [terminal UI](#the-terminal-ui)
that walks you through these commands.

## The terminal UI

Running `epicstaff-store` with nothing after it opens a terminal UI. It needs the `tui` extra,
which adds [Textual](https://textual.textualize.io/). The plain install does not include it, and
neither does a plugin backend:

```bash
uv tool install './src/store_cli[tui]'
```

The UI opens only when a person is at a terminal: standard input, output and error are all
terminals, `TERM` is not `dumb`, and none of `--json`, `--no-input`, `EPICSTAFF_STORE_OUTPUT=json`
or `CI` is set. Otherwise the bare command prints its usage and exits as before, so a script or an
agent never waits on a screen. Without the extra, the bare command prints its usage and one line
on installing `epicstaff-store[tui]`. Every command with arguments behaves exactly as this page
describes, with or without the extra.

### Start and sign-in

The UI starts on the EpicStaff octopus. With a kept sign-in that the market still accepts (the
one this folder used last, else the one used last anywhere, else the default), it goes to the
main screen after about a second. Otherwise the octopus moves up and the sign-in
fields appear beneath it:

- **Market** is filled with the last market you used. Press `↓`, or start typing, for the
  accounts you signed in with before, one row each (`localhost:8090 · dev@example.com`).
  Choosing one fills **Market** and **Email**. An address without a scheme is `http://`
  for `localhost`, `127.0.0.1` and `[::1]`, and `https://` for any other host.
- **Password** is masked. When the account has two-factor sign-in, the same line becomes
  **Code** for the code from your authenticator app.
- A refusal shows as one red line. `esc` continues without signing in. The market views then
  say so, and `S` signs in later.

Any key skips the splash. With `TEXTUAL_ANIMATIONS=none`, nothing moves or blinks.

### Accounts

Each account you sign in with is kept as its own [profile](#credentials-and-profiles), so
several accounts at one market (an administrator and a developer, say) are all kept. The
profile is named after the e-mail's local part: `dev@…` is `dev`, `Admin.Ops@…` is
`admin-ops`. When another account at that market already holds the name, `-2`, `-3`… is added.
An account signing in again keeps its profile, whatever its name, so an earlier `default` stays
`default`.

`S` lists every sign-in kept on this machine: market, e-mail, role, profile and when it
expires. An expired session is listed too, as "expired". Listing them reads the credentials
file without changing it. `enter` on one switches to it at once, with no password. The UI
remembers it for this folder and reloads every pane as that account. A build the folder is
following through the market check goes on being followed as the new account. The Review menu
item follows the new account's role. An expired sign-in opens the sign-in fields filled with its
market and e-mail. The last row, "sign in to another account…", opens them empty, and `esc`
there leaves the current account as it was. `O` signs out of the current account only: other
profiles stay kept.

While a command runs, `S` waits ("wait: …"): the command's result belongs to the account it
started as, and it is always shown and remembered. A credentials file the UI cannot use (open to
other users, not this tool's) is named in red instead of the list.

With `EPICSTAFF_MARKET_TOKEN` set, every command sends that token, whatever profile it names.
The header then shows the token's account as the market reports it, followed by "account from
EPICSTAFF_MARKET_TOKEN", Review follows that account's role, and `S` says that switching is off
until the variable is unset.

Every market command the UI runs uses the current account. On the command line (`:`), a
`--profile` you type is used instead, at the current market, and a `--market` you type is used
as typed.

### Layout

```text
<header>
╭ Menu ──────╮╭ [2] Plugins › weather › Builds ─────────────────────────────────────╮
│ 1 Folder   ││ Builds │ Listing │ Versions                                        │
│ 2 Plugins  ││ VERSION  NUMBER  STATE     UPLOADED     USED BY      RELEASE ID     │
│ 3 Keys     ││ ◐ 0.2.0  2       checking  today 11:00  -            rel-…          │
│ 4 Account  ││ ✓ 0.2.0  1       ready     today 10:12  0.2.0 draft  rel-…          │
│ 5 Review   ││                                                                     │
╰────────────╯╰─────────────────────────────────────────────────────────────────────╯
<key bar: only the keys that work here · the last message>
```

- **Header.** One line with the market, your e-mail, role and profile, and the plugin folder you
  work on: `epicstaff-store │ <market> · <email> (<role>) · <profile> │ <plugin id> <version>
  <folder>`. On the
  right, a spinner while any request to the market is in flight, with the command that is
  running or the number of builds being watched, and `market: wait <n>s` while the market has
  asked to be left alone ([What it finds and remembers](#what-it-finds-and-remembers)).
- **Panes.** The menu on the left and the work pane on the right. The focused pane's border is
  the accent colour. The work pane's title is its path, for example
  `[2] Plugins › weather › Builds`. The selected row is a full-width accent bar.
- **Marks.** `✓` passed or ready, `◐` in progress, `✗` failed or refused, `○` not done.
- **Popups.** Every question opens a popup over the dimmed panes: a box with the action's
  name in its border. An action that needs several answers asks them in one popup, one at a
  time, and the border shows the step, such as `step 2 of 3`. When the command it starts asks
  for your password or a code, those are further steps of the same popup, and the border shows
  `step 4` without a total: the command decides whether it needs a code. `esc` goes back a step,
  and on the first step it cancels. While the command runs, `esc` hides the popup and the UI
  works again; the key bar says what runs, and a later question opens a popup again. `ctrl+c`
  quits from any popup. While a popup is open, the key bar lists its keys. A popup can ask for:
  - **Text**, such as a label, a reason or a message: `enter` accepts.
  - **A path**, such as a folder, a key file, an image or where to save a download: `tab`
    completes it, and several matches are listed under the field.
  - **One choice** of a list: `↑` `↓` or `j` `k` move, and `enter` chooses.
  - **Several choices**, as `[x]` boxes with a line of help each (a CI token's scopes): `space`
    ticks the highlighted one, `a` ticks all or none, and `enter` accepts.
  - **Yes or no**, naming what it acts on and what happens: `y` or `enter` for yes, `n` or `esc`
    for no. One that destroys something (revoke, delete, discard, end a session) has a red
    border, says so, and takes only `y` for yes: `enter` does nothing there.
  - **Your password or a two-factor code**, when the command needs it: masked, cleared from the
    field as soon as you press `enter`, and never shown, logged or kept.
  - **Text shown once**, such as a new CI token, a two-factor secret or recovery codes: copy it,
    then press `enter` to close it. It is not kept and not shown again.
- **Key bar.** Only the keys that do something on the focused row are listed. The last message
  (what runs, what was done, what failed) is on its right.
- **Size.** The UI needs at least 80 × 24 cells. In a smaller terminal it shows a single line
  asking for a larger one.

### Keys

| Where | Key | What it does |
|---|---|---|
| Everywhere | `1`–`5` | Jump to a menu item |
| | `tab`, `shift+tab`, `h`, `l` | Move between the menu and the work pane |
| | `↑` `↓`, `j` `k` | Move in a list |
| | `enter` | Open the selected row, or drill into it |
| | `esc` | Go back up a level, close help or command output; in a popup, go back a step or cancel |
| | `/` | Filter the focused list |
| | `ctrl+r` | Refresh: read again from the market what the view shows (`r` too, in Folder and Plugins). A second press within 2 seconds of the last reload that read the market reads nothing and says "just reloaded"; Folder reads nothing from a market and always refreshes |
| | `?` | Show this key map in the work pane |
| | `:` | Command line: run any command; `tab` completes its words |
| | `L` | Show or hide the log of the last commands |
| | `S` | Your kept sign-ins: switch account or market, or sign in to another ([Accounts](#accounts)) |
| | `←` `→`, `[` `]` | Previous or next tab, from the work pane or the menu (Plugins with a plugin open, Account, a release in Review). Only a text field keeps `←` `→`, to move its cursor |
| | `shift+←` `shift+→` | Scroll a pane wider than the screen sideways |
| | `q`, `ctrl+c` | Quit |
| Folder | `enter` | Work on the selected folder |
| | `o` | Open another folder by its path |
| | `n` | Make a new plugin: a copy of the weather sample with your plugin id, version 0.1.0 |
| | `v` | [`validate`](#epicstaff-store-validate) the folder |
| | `p` | Ask for the secret key (filled with the one this folder used last; `tab` completes the path), [`pack`](#epicstaff-store-pack), then [`verify`](#epicstaff-store-verify) the package. A package that fails verification counts as a failed pack and is not kept |
| | `u` | Upload the last package, then open its build in Plugins and watch it |
| | `a` | Choose the built app (a folder holding `index.html`) and its `package-lock.json`; remembered for this folder. Without them, `v` and `p` ask for them first |
| | `w` | Choose the SDK wheel to add while the backend's lock does not pin the SDK; remembered for this folder |
| | `c` | Forget a path remembered for the selected folder: the built app, its lock, the SDK wheel, the signing key (no longer offered in any folder) or the last package. Pick it, then confirm |
| | `x` | Forget the selected folder: it leaves the list with everything remembered for it. Asks first |
| | | Forgetting changes only `terminal-ui.json`: no folder or file is touched |
| | | A validate or pack that fails, or passes with warnings, lists every problem or warning in the work pane; `esc` closes it |
| Plugins | `enter` | Open a plugin; on a build, its details: Findings, Permissions, Diff, Files, Log |
| | `←` `→`, `[` `]` | Previous or next tab: Builds, Listing, Versions, or a build's tabs |
| Plugins › Builds | | Each upload of a version, with its `NUMBER` and the version that chose it (`USED BY`); submitting is on Versions |
| Plugins › Listing | `e` | Edit the Store page draft in `$VISUAL` or `$EDITOR`. An unchanged draft is not saved |
| | `m` / `x` | Add an image / delete the selected image |
| | `d` | Discard the draft |
| | | A saved draft goes to review with your next version's submit (`s` on Versions); the pane says where it is. Only on a market older than that does `s` submit the draft on its own |
| Plugins › Versions | `n` | New version: pick a ready build no other version chose (or none yet), its name (filled with the build's version), and What's new. Offered only when the plugin has no unreleased version: every version is released, revoked or `cannot_be_published` |
| | `b` | Choose the selected draft's build among the ready builds of its version, or clear it |
| | `e` | Edit the selected draft's What's new in `$VISUAL` or `$EDITOR`. An unchanged text is not saved |
| | `c` | Rename the selected draft. A build of the old name is no build of the new one, so its choice is cleared |
| | `s` / `w` | Submit the selected draft for review, with the Store page draft (the question says whether one goes) / withdraw it from review (asks `y`/`n`) |
| | `x` | Delete the selected draft version; its builds stay |
| | `D` / `U` | Deprecate the selected version with a message / undeprecate it |
| | | A key shows only when the market lets you do it to the selected version now (its `can`). `STORE PAGE` names the page revision that went to review with a version. `revoked` and `cannot_be_published` versions are final and marked `✗`; a state the tool does not know is shown as the market sends it. Opening the tab says what needs you now (the plugin's `attention`). From a market older than versions, Versions lists the published versions and only `D` / `U` work |
| Keys | `n` | Create a signing key ([`keygen`](#epicstaff-store-keygen)) |
| | `r` | Register the selected key with the market |
| | `x` | Revoke the selected key on the market. It leaves the list at once |
| | `R` | Show the revoked keys too, or hide them again. They are hidden by default, and hidden again when you leave Keys; the key bar says how many are hidden |
| | `enter` | The uploads signed with the selected key |
| Account | `←` `→`, `[` `]` | Profile, Two-factor, Sessions, Pending, Tokens |
| Account › Profile | `e` / `P` | Change the display name / the password |
| Account › Two-factor | `e` / `d` | Turn two-factor sign-in on / off |
| Account › Sessions | `x` | End the selected session |
| Account › Pending | `a` / `r` / `c` | Approve / reject / cancel the selected pending action |
| Account › Tokens | `n` | Create a CI token: its label, the scopes it gets (ticked in a list) and the days it lasts, then your password and a code. It is shown once and not kept. To keep a token as a profile here, or restrict it to some plugins, use [`market dev tokens create`](#epicstaff-store-market-dev-tokens-create) with `--save-as` or `--plugin` |
| | `x` | Revoke the selected token. It leaves the list at once |
| | `R` | Show the revoked and expired tokens too, or hide them again. They are hidden by default, and hidden again when you leave the tab; the key bar says how many are hidden |
| Account | `O` | Sign out of the current account; other kept accounts stay |
| Review (administrators only) | `enter` | A release's details: What ships, Findings, Permissions, Diff, Files, Log (`←` `→`, `[` `]`) |
| | `a` | Approve (asks `y`/`n`) |
| | `r` | Reject with a reason |
| | | Approve and reject, from a release's details only, name the submission those details were read with (`--submission`); a queue that showed another, or a build submitted again since (`submission_changed`), decides nothing and the queue is read again |
| | `d` | Download the package to a path you give |

Every Store page change (draft, submit, discard, deprecate, undeprecate) names the page revision you saw. When the page changed since, the market refuses it with `revision_conflict` and sends the page as it is now, which the pane shows at once: try again. An edit you made in your editor (the draft, a version's What's new) is not lost: it stays in its file, and the TUI offers to open it again on top of what is there now, sent with the new revision.

The command line (`:`) runs every command except `dev`. It refuses the options that wait or read
standard input (`--wait`, `--wait-timeout`, `--follow`, `--token-stdin`). Its output appears in
the work pane, and `esc` closes it.

### What it finds and remembers

- **Found by itself.** In a plugin folder, Pack finds the built app in `spa/dist` (when the
  manifest has an app) and, for a backend whose lock does not pin the SDK yet, the newest
  `epicstaff_plugin-*.whl` in `dist/` of the folder, its parent or the current directory, for
  `--local-wheel`. It asks only for what it did not find.
- **Remembered.** For each plugin folder, the UI keeps the market, the profile, the signing key
  path, the last package, whether the folder was validated, and the build you uploaded with the
  state it was last seen in. Across folders it keeps the markets you signed in to (address and
  e-mail), the folders you opened and the key files you used. All of it is kept in
  `terminal-ui.json` beside the [kept credentials](#credentials-and-profiles), mode `0600`. It
  never keeps a password, code, token or key: a value that looks like a secret is refused.
- **Watching a build.** After an upload, and whenever a build of yours is still in the market
  check, the UI asks the market again after 5 seconds, doubling up to 30 seconds. When the market
  says to try later (exit `7`), the UI keeps the last state and waits as long as the market asks.
  When you reopen the UI and the build you uploaded from this folder is still being checked, it
  is watched again. Once that build is ready, failed, rejected or submitted, it is not. Quitting
  stops every watch at once.
- **One read per screen.** Each pane, and a plugin's or a release's details, is drawn from one
  [view](#epicstaff-store-market-view) of the market, every tab of it from the same copy. The
  copy is kept for 15 seconds, for the account and market it was read as: opening a pane or a
  tab within them draws it at once and reads nothing; after them it is read again when shown.
  A screen asked for again while it is being read waits for that read. A build's or a release's
  findings, permissions, diff, files and log are read when their tab is first shown, and kept as
  long. `ctrl+r` reads the screen again, at most once every 2 seconds. Signing in or out
  (`S`, `: market login`, `: market logout`) forgets what was read for that profile. A plugin's
  view lists the first page of its builds; when it has more, `b` reads them all before asking.
- **One request per change.** A change asks everything in its popup first (your password and
  code too), then sends one request that asks the market to answer with the screen's view; the
  pane is drawn from that answer, with no read of its own. When the market refuses with a
  conflict (`revision_conflict`, `submission_changed`, ...), its answer carries the screen as
  it is now, and the pane shows it. Only turning two-factor sign-in on (the market sends the
  secret before you type a code) and registering a key (the market sends a challenge to sign)
  take two requests. A market older than views does not answer with them: the screen is read
  once more after the change, from that market's own lists. Such a market is asked again at
  most once a minute whether it serves views, so an upgrade is noticed without restarting.
- **Reads and the market's limit.** A market answers too many requests with
  `too_many_requests` and how long to wait (`Retry-After`). Until then the header counts down,
  and no read of that market is sent or retried: a pane shows the refusal, and `ctrl+r` reads
  it once the wait is over. A change you make is never repeated by itself.
- **A person, not exit `6`.** A command that needs a person asks you in a popup, so it does not
  end with exit `6`.

## Exit codes and output

Every command exits with:

| Code | Meaning |
|---|---|
| `0` | It succeeded. `verify` also exits `0` for an Untrusted package; `dev` when you stop it |
| `1` | The source or package breaks a rule, or `dev` could not start |
| `2` | It was called wrongly: a missing file, a bad option, an output that already exists |
| `3` | The outcome is not known: a `--wait` ended before a decision ([`market dev upload`](#epicstaff-store-market-dev-upload), a [pending action](#pending-actions)), or Ctrl-C (or Ctrl-D at a question) stopped it |
| `4`–`7` | The market service commands only: sign in, not permitted, a person must confirm, try later ([Exit codes of the market service commands](#exit-codes-of-the-market-service-commands)) |

The rules a source or package breaks are printed on standard output, grouped by the file they
are about, under a heading that counts them:

```
✗ weather 0.7.0 — 2 problems
manifest.json
  id: 'admin' is reserved
spa/passwd
  is a symbolic link
```

With `--json` each problem keeps the `loc` EpicStaff's upload answers with, such as
`manifest.id` or `package.spa/passwd` ([Manifest and package format](manifest.md#errors)): read
that, not the text. A wrong call is printed on standard error as
`epicstaff-store: error: <message>`. Every command takes `--help`.

### Asking for a value left out

At a terminal, a command asks for a required value you left out instead of failing, one question
at a time, in the order the command declares them, on standard error. `pack` alone, in a folder
that is not a plugin's, asks:

```
Plugin source folder: plugin-samples/weather
Package file to write [weather-0.7.0.esplugin]:
```

- A default is shown in brackets; Enter takes it. `validate`, `pack`, `sign`, `verify` and
  `market dev upload` default to the current folder when it holds a `manifest.json`, or to its
  only `.esplugin` file. A choice lists its values: `Purpose [production/development] (production)`.
- Tab completes a path, and `~` is your home folder.
- An answer that does not fit (a file that does not exist, a value not among the choices, a
  number out of range) is asked again, with the reason.
- A secret, such as a password, a two-factor code or a setup link, is read from the terminal
  itself (`/dev/tty`, or the console on Windows) and is not shown as you type.
- Ctrl-C, or Ctrl-D at a question, stops it: `interrupted`, exit `3`.

Nothing is ever asked with `--no-input`, `--json` or `EPICSTAFF_STORE_OUTPUT=json`, when the
`CI` variable is set to anything but empty, or when standard input is not a terminal (a pipe, a
file, `< /dev/null`). A value left out is then a usage error, exit `2`, at once, and nothing waits
for input. A password or a code, which only a person gives, is
[`human_confirmation_required`](#human-only-actions-and-confirmations), exit `6`, instead.
Options that exclude each other, such as `market revoke`'s `--version` and `--all-versions`, are
never asked for: give one.

### Output for a person

Without `--json`, output is written for a person and its wording may change; a script reads
`--json` instead.

- `✓` starts a success, `✗` a failure and `!` something worth a look (`! untrusted`, a warning).
  A result's details follow as an aligned block (`pack`, `keygen`, `sign`, `verify`). Where the
  terminal's encoding cannot write them, they are `+`, `x` and `!`.
- After a success, `Next:` on standard error names the command you most likely run next, such as
  `Next: epicstaff-store market dev upload weather-0.7.0.esplugin --wait`. It never appears with
  `--json`.
- Colour is used only when the output is a terminal and `NO_COLOR` is unset or empty; `TERM=dumb`
  turns it off, and `FORCE_COLOR` (anything but `0`) turns it on for a pipe. A table is cut to the
  terminal's width; a pipe gets it whole.
- Text that comes from a package or a market, a problem's message and place included, is printed
  without its control characters, so it cannot drive your terminal.

### JSON output

Every command takes `--json`: it then prints exactly one JSON document on standard output, and
nothing else, whatever happens. Setting `EPICSTAFF_STORE_OUTPUT=json` in the environment does the
same for every command, for an agent or a CI job that always wants it. The format never switches
by itself: piping the output or writing it to a file still prints for a person.

```json
{"ok": true, "data": {...}}
{"ok": false, "error": {"code": "package_invalid", "message": "...", "status": null,
                        "retry_after": null, "details": {"problems": [...]}}, "exit_code": 1}
```

- `ok` says which of the two it is; `exit_code` is the process's exit code, the same as without
  `--json`.
- `data` is the command's result: what each command's section lists under `--json`.
- `error.code` is stable: a code is never renamed or given another exit code; new ones may be
  added. `status` and `retry_after` are set only by a [market service
  command](#output-and---json), from the market's answer. `details` holds what the code's row
  below names, or `null`.
- The `!` lines of `validate`, `pack` and `dev` that ask for a look are `data.warnings`, a list
  of `{"code", "message"}`, and `details.warnings` when the command fails after one. `pack`'s
  `note: packing <file> as …` is `data.spa_lock`; the notes of `market revoke` and
  `market check` are `data.notes`, a list of strings.
- Nothing is ever asked at the terminal ([Asking for a value left out](#asking-for-a-value-left-out)).
- Standard error carries [progress events](#progress-events), one JSON object per line.
- A rule a package breaks is a problem, `{"loc", "code", "message"}`: `loc` as above, `code`
  `secret_found` for a file that holds an EpicStaff key or a runtime file (remove the file from
  the source; never quote it) and `invalid` for every other rule.
- What would reach standard output from anything else, such as `pip` under `--download-wheels`,
  or uvicorn and your backend under `dev`, goes to standard error instead.
- A command line the parser refuses is the same document, `code` `usage`, `details.usage` the
  command's usage line, exit `2`, when `--json` is on the command line before any `--` or the
  variable is set. `--help` always prints text. Characters outside ASCII are escaped.

The codes of the commands that work on this machine:

| `error.code` | Exit | When | `details` |
|---|---|---|---|
| `usage` | `2` | Called wrongly: a bad or missing option, a missing or unreadable file or key, an output that cannot be written | `problems` when files of the source made it wrong (`dev`); `usage` for a refused command line |
| `file_exists` | `2` | `keygen`: a key file already exists | — |
| `package_invalid` | `1` | The source or package breaks a rule (`validate`, `pack`, `sign`, `verify`, `market add`) | `problems` |
| `signature_invalid` | `1` | `verify`: the signature does not belong to the package | `key_id` |
| `market_invalid` | `1` | A market folder breaks a rule (`market check`), or a value for a market file does (`market init`, `add`, `listing`, `revoke`, `set-access`, `rotate-key`, `finish-rotation`) | `problems`; `reason` (`invalid`, `signature_invalid`, `unknown_key`, `unsupported_protocol`) and `key_id` from a market file |
| `start_failed` | `1` | `dev` could not start | `problems` for the source; `not_installed` for the lock |
| `interrupted` | `3` | Stopped with Ctrl-C before it finished: check what it may have written. A person reads `epicstaff-store: interrupted: stopped` | — |
| `internal_error` | `1` | A fault in this tool, not in your input; `message` is the exception's type and message. Without `--json` a person reads the traceback; please report it | — |

The market service commands add their own and the market's codes:
[Output and `--json`](#output-and---json).

| `data.warnings[].code` | Command | Meaning |
|---|---|---|
| `spa_not_checked` | `validate` | The source has an app and no `--spa-dir` was given |
| `sdk_not_pinned` | `validate` | `backend/requirements.lock` does not pin `epicstaff-plugin` yet |
| `spa_lock_missing` | `pack` | No `package-lock.json` for the app was found; a market blocks it |
| `source_version_differs`, `public_paths_differ`, `lock_differs` | `dev` | The source, or this environment, differs from what EpicStaff installed |
| `row_level_security_not_forced` | `dev` | Row-level security policies do not apply to this backend for the named tables |
| `api_not_on_this_machine`, `runtime_file_not_ignored`, `runtime_file_readable_by_others` | `dev` | The runtime file needs a look |
| `docker_bridge_host` | `dev` | On Linux: listen on the Docker bridge address with `--host` |

```bash
epicstaff-store validate plugin-samples/weather --spa-dir plugin-samples/weather/spa/dist --json
EPICSTAFF_STORE_OUTPUT=json epicstaff-store verify weather-0.7.0.esplugin
```

### Progress events

With `--json`, a long command reports its progress on standard error, one JSON object per line,
each with an `event` field, while standard output stays the one result document. Without
`--json` the same progress is printed for a person. Lines that are not such objects come from
other programs (`pip`, uvicorn, your backend): skip them. Event names and fields are stable; new
ones may be added. [`describe --json`](#epicstaff-store-describe) lists them.

| `event` | Fields | Command | When |
|---|---|---|---|
| `note` | `message` | any | A line a person reads without `--json`: what the command did or does next |
| `phase_started` | `phase`; `platform`, `requirements` for `download_wheels` | `pack` | A step began: `check_source`, `download_wheels` (once per platform, with `--download-wheels`), `write_package`, `read_back` |
| `phase_finished` | `phase`; `platform`, `wheels` for `download_wheels`; `files` for `write_package` | `pack` | The step ended |
| `upload_started` | `file`, `size` (bytes) | `market dev upload` | The package starts streaming |
| `upload_progress` | `sent`, `total` (bytes) | `market dev upload` | At most every half second, and once at the end |
| `uploaded` | `release_id`, `state`, `status_url` | `market dev upload` | The market accepted the upload as a build |
| `build_state` | `release_id`, `state`, `failure_code` | `market dev upload --wait` | The build's state changed (`verifying`, `checking`, `ready`, `in_review`, `failed`, ...) |
| `build_verdict` | `release_id`, `state` | `market dev upload --wait` | The build reached a state you or a person decide from |
| `wait_stopped` | `reason` | `market dev upload --wait` | The wait ended before a decision (exit `3`): the time ran out, or the market stopped answering |
| `pending_action_created` | `id`, `summary`, `expires_at` | a market command a token's `request` scope turns into a [pending action](#pending-actions) | The market keeps it for the token's owner to approve |
| `pending_action_status` | `id`, `status` | the same, with `--wait` | The pending action's status changed |
| `backend_starting` | `id`, `version`, `installed_version`, `backend_url`, `plugin_url` | `dev` | The checks passed and uvicorn is starting |
| `warning` | `code`, `message` | `dev` | What needs a look while the backend runs; the same entries are `data.warnings` at the end |
| `backend_ready` | `backend_url`, `plugin_url` | `dev` | The backend's port accepts connections |

```
{"event":"phase_started","phase":"check_source"}
{"event":"phase_finished","phase":"check_source"}
{"event":"phase_started","phase":"write_package"}
{"event":"phase_finished","phase":"write_package","files":26}
```

## `epicstaff-store validate`

Usage: `epicstaff-store validate <target> [--spa-dir <directory>] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<target>` | A plugin source directory, or a built `.esplugin` file |
| `--spa-dir <directory>` | The built single-page app, checked with a source directory. Not allowed with a package (exit `2`) |
| `--json` | Print one [JSON document](#json-output); `data`: `kind` (`source` or `package`), `path`, `id`, `version`, `signed` (a package's; `null` for a source), `warnings` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store validate plugin-samples/weather --spa-dir plugin-samples/weather/spa/dist
epicstaff-store validate weather-0.7.0.esplugin
```

It checks every rule of [Manifest and package format](manifest.md) that does not depend on a
deployment: the deployment's permission catalog and its platform maximums are checked only by
EpicStaff, at upload. That includes the secret scan: a file that holds an EpicStaff key or a
runtime file is refused ([Keep secrets out of a package](../how-to/sign-and-package.md#keep-secrets-out-of-a-package)).

| Output | When |
|---|---|
| `✓ <id> <version> is valid (source)` | A source directory passed |
| `✓ <id> <version> is valid (package, signed)` or `(package, unsigned)` | A package passed. Whether the signature is trusted is `verify`'s question |
| `! the single-page app was not checked; pass the built app with --spa-dir` | A source with an `spa` section, without `--spa-dir` |
| `! backend/requirements.lock does not pin epicstaff-plugin; pack with --local-wheel <epicstaff-plugin wheel> to add it` | A source whose lock does not pin the SDK yet. A package must pin it |
| `✗ <target> — <n> problems`, then the problems by file | It breaks a rule, exit `1` |

## `epicstaff-store pack`

Usage: `epicstaff-store pack <source> --out <file> [--spa-dir <directory>] [--spa-lock <file>] [--key <secret key>] [--download-wheels] [--platform <tag>]... [--local-wheel <wheel>]... [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<source>` | The plugin source directory |
| `--out <file>` | Required. The package to write. An existing file is replaced |
| `--spa-dir <directory>` | The built single-page app; required when the manifest has `spa`. Its files become `spa/` in the package |
| `--spa-lock <file>` | The single-page app's `package-lock.json`, packed as `locks/spa/package-lock.json` so the signature covers it; a market checks the app's dependencies against it. Only with an `spa` manifest section. Default: `<source>/spa/package-lock.json`, then `package-lock.json` in the folder above `--spa-dir`, the first that is a regular file. None found is a `!` line, not an error, but a market blocks an app without its lock. At most 32 MiB |
| `--key <secret key>` | An unencrypted minisign secret key to sign with. Without it the package is unsigned |
| `--download-wheels` | Downloads a binary wheel of every `backend/requirements.lock` entry for each target platform into the package's `backend/wheels/`, with `pip download` and the lock's hashes. Needs `pip` in the Python that runs `epicstaff-store`. Refused (exit `2`) when the source keeps its own `backend/wheels/` |
| `--platform <tag>` | A Linux wheel platform to download for; repeat for more. Only with `--download-wheels`. Default: `manylinux_2_28_x86_64` and `manylinux_2_28_aarch64`, the platforms EpicStaff's plugin node runs on |
| `--local-wheel <wheel>` | A wheel no index has, such as the SDK wheel, added to `backend/wheels/` and pinned in the **packaged** lock. Repeat for more |
| `--json` | Print one [JSON document](#json-output); `data`: `path`, `id`, `version`, `files`, `size` (bytes), `sha256` (of the package file), `signed`, `key_id` (`null` unsigned), `spa_lock` (the lock file packed, or `null`), `notice` (the open-code notice), `warnings` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store pack plugin-samples/weather --spa-dir plugin-samples/weather/spa/dist --download-wheels --local-wheel dist/epicstaff_plugin-0.1.0-py3-none-any.whl --key ~/keys/acme-plugins.key --out weather-0.7.0.esplugin
```

It prints the [open-code notice](../README.md#before-you-start) first, then validates the source,
writes `CONTENTS.json`, signs it when `--key` is given, writes the package, and reads it back
with the rules EpicStaff applies. For a plugin with an app it says which lock it packed
(`note: packing <file> as locks/spa/package-lock.json`) or warns that it found none. On success
it prints:

```
✓ packed weather 0.7.0
  file      weather-0.7.0.esplugin
  size      337.4 KB
  files     26
  sha256    840b5f5c4bd9…66e5
  signed    key 20C86926A572DBAD
  spa lock  plugin-samples/weather/spa/package-lock.json
Next: epicstaff-store market dev upload weather-0.7.0.esplugin --wait
```

`signed` is `no` for an unsigned package. A problem at any step is printed grouped by file
([Exit codes and output](#exit-codes-and-output)), exit `1`, and no package is left behind.

The package is deterministic, it copies `backend/` and `database/` as it finds them apart from
`__pycache__`, `.DS_Store` and `backend/requirements.in`, and it never writes into the source:
[Sign and package a plugin](../how-to/sign-and-package.md) has the details.

## `epicstaff-store keygen`

Usage: `epicstaff-store keygen --out <prefix> [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `--out <prefix>` | Required. Writes `<prefix>.key`, the secret key, readable by you only, and `<prefix>.pub`, the public key. Exit `2` when either file exists: `keygen` never overwrites a key |
| `--json` | Print one [JSON document](#json-output); `data`: `key_id`, `fingerprint`, `public_key`, `secret_key_path`, `public_key_path`, `trusted_keys_entry`; never the secret key. An existing file is `file_exists` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store keygen --out ~/keys/acme-plugins
```

```
✓ created a signing key pair
  key id       41B1052724E3F245
  fingerprint  SHA256:+lmGXuwD9D/dmLItAd1vobhZIHB4A68ekbPsZ2ukbk0
  secret key   /home/you/keys/acme-plugins.key (unencrypted; keep it private)
  public key   /home/you/keys/acme-plugins.pub
  trust entry  acme-plugins:<public key> (a PLUGINS_TRUSTED_SIGNING_KEYS entry)
```

The files are minisign keys. The name in the `trust entry` line is the prefix's file name, with any
character but letters, digits, `.`, `_` and `-` turned into `-`, at most 64 characters; it is
only a label, and operators may choose their own.

The fingerprint is `SHA256:` and the unpadded base64 of the SHA-256 of the public key. The key id
is chosen at random, so only the fingerprint identifies the key: when someone has to recognize
your key, give them both ([Keys](../explanation/trust-and-signing.md#keys)).

## `epicstaff-store sign`

Usage: `epicstaff-store sign <package> --key <secret key> [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<package>` | A built `.esplugin` file |
| `--key <secret key>` | Required. An unencrypted minisign secret key |
| `--json` | Print one [JSON document](#json-output); `data`: `path`, `id`, `version`, `key_id`, `fingerprint` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store sign weather-0.7.0.esplugin --key ~/keys/acme-plugins.key
```

It replaces the package's signature, if it has one, in place, and prints
`✓ signed <id> <version>` with the file, key id and fingerprint. A package that breaks a rule, its
old signature aside, is refused with its problems grouped by file, exit `1`. To sign with a password-protected key, use
minisign itself: [Sign or re-sign](../how-to/sign-and-package.md#4-sign-or-re-sign).

## `epicstaff-store verify`

Usage: `epicstaff-store verify <package> [--trusted-key <name>:<public key>]... [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<package>` | A built `.esplugin` file |
| `--trusted-key <name>:<public key>` | A key to trust, as an entry of `PLUGINS_TRUSTED_SIGNING_KEYS`; repeat for more. A malformed entry is exit `2` |
| `--json` | Print one [JSON document](#json-output); `data`: `path`, `id`, `version`, `trust` (`trusted` or `untrusted`), `signature` (`valid`, `absent` or `unknown_key`), `key_id`, `key_name` (`null` when none). An invalid package is `package_invalid`, an invalid signature `signature_invalid` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store verify weather-0.7.0.esplugin --trusted-key acme-plugins:<public key from keygen>
```

| Output | Exit | Meaning |
|---|---|---|
| `✓ trusted`, then `key id`, `key name` | `0` | Signed with one of the keys, and the signature verifies |
| `! untrusted`, then `key id` | `0` | Signed with a key not given; EpicStaff installs it with an Untrusted warning |
| `! untrusted`, then `key id  none (unsigned)` | `0` | Not signed |
| `✗ invalid`, then `key id`, `reason` | `1` | The signature does not belong to this package; EpicStaff refuses it |
| `✗ <package> is invalid — <n> problems`, then the problems by file | `1` | The package breaks a rule |

[Trust and signing](../explanation/trust-and-signing.md) explains each result.

## `epicstaff-store schema`

Usage: `epicstaff-store schema --out <file> [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `--out <file>` | Required. Where to write the manifest's JSON Schema. Exit `2` when it cannot be written |
| `--json` | Print one [JSON document](#json-output); `data`: `path`, `schema` (the manifest's JSON Schema itself) |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
uv run --frozen --project src/store_cli epicstaff-store schema --out docs/plugins/reference/manifest.schema.json
```

It prints `wrote <file>`. [`manifest.schema.json`](manifest.schema.json) is generated this way.

## `epicstaff-store market init`

Usage: `epicstaff-store market init <directory> --key <secret key> --name <name> [--description <text>] [--homepage <url>] [--contact <address>] [--access public|token] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder, made if missing. Exit `2` when it already holds a market file |
| `--key <secret key>` | Required. The market's unencrypted minisign secret key, listed as its active signing key |
| `--name <name>` | Required. The market's name, 1–64 characters, shown in EpicStaff |
| `--description <text>` | One paragraph about the market, 1–500 characters |
| `--homepage <url>` | The market's web page, an `https://` URL |
| `--contact <address>` | An e-mail address or URL to reach the market's operator |
| `--access public` or `--access token` | Whether the market's host asks for a read token (`market.json`'s `access`). Default `public`. The host enforces it, not the files: see [Make the market private](../how-to/publish-a-market.md#make-the-market-private). Change it later with [`market set-access`](#epicstaff-store-market-set-access) |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `name`, `access`, `key` (`{"key_id", "fingerprint"}`) |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market init acme-market --key ~/keys/acme-market.key --name "Acme plugins" --contact plugins@acme.example
```

It writes `market.json`, an empty `revocations.json` (sequence 1) and an empty `index.json`
(sequence 1, `revocations_sequence` 1, valid for 30 days), each with its `.minisig`, and prints
`initialised market '<name>' in <directory>`, `key id: <key id>` and
`fingerprint: <fingerprint>`. A value the [market protocol](market-protocol.md#marketjson)
refuses is printed as `✗ the market folder — <n> problems` and the problems grouped by file, exit
`1`, and nothing is written.

## `epicstaff-store market add`

Usage: `epicstaff-store market add <directory> <package> --key <secret key> [--summary <text>] [--channel stable|beta] [--changelog <file>] [--repository <url>] [--commit <commit>] [--tag <tag>] [--source-visibility public|private] [--built-by market|developer] [--declared-repository <url> --declared-commit <commit>] [--valid-for-days <days>] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `<package>` | The `.esplugin` file to publish. A signature it carries is replaced |
| `--key <secret key>` | Required. A key that may publish in the market: an active signing key, or, while the market [rotates its key](#epicstaff-store-market-rotate-key), only the retiring key (exit `2` otherwise) |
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
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `id`, `version`, `channel`, `package_path`, `sha256`, `size`, `index_sequence`, `key` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market add acme-market weather-0.7.0.esplugin --key ~/keys/acme-market.key --channel beta --valid-for-days 14
```

It reads the package with the rules EpicStaff applies at upload, writes it to
`packages/<id>/<version>.esplugin` signed with the market's key, lists the version in
`index.json` with what the manifest says and the written file's SHA-256 and size, raises the
index's sequence by one, sets its `revocations_sequence` to the sequence of the folder's
`revocations.json`, and sets a new `generated_at` and `expires_at`. The plugin's name and
publisher are taken from the manifest when this is its newest version, and so is its
description, unless the listed description differs from the previous newest version's manifest:
a Markdown description set with [`market listing`](#epicstaff-store-market-listing) stays. It
prints
`added <id> <version> as <path> (index sequence <n>)`, `key id: <key id>` and
`fingerprint: <fingerprint>`.

Nothing is written when it refuses: a version already listed (build metadata aside), a package
file already there, or an index that names a newer `revocations.json` than the folder holds is
exit `2`; a package that breaks a rule or declares more than 100 `access`
resource types, or options the index refuses, are printed as
`✗ <subject> — <n> problems` and the problems grouped by file, exit `1`.

## `epicstaff-store market listing`

Usage: `epicstaff-store market listing <directory> <plugin> --key <secret key> [--summary <text>] [--description <file>] [--data-disclosure <file>] [--category <slug>]... [--tag <slug>]... [--homepage <url>] [--support-url <url>] [--privacy-policy-url <url>] [--repository <url>] [--icon <file>] [--screenshot <file> [<caption>]]... [--clear <field>]... [--valid-for-days <days>] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `<plugin>` | The id of a plugin the market lists. Exit `2` when it lists no version of it yet: publish one with [`market add`](#epicstaff-store-market-add) first |
| `--key <secret key>` | Required. A key that may publish in the market: an active signing key, or, while the market [rotates its key](#epicstaff-store-market-rotate-key), only the retiring key (exit `2` otherwise) |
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
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `id`, `index_sequence`, `copied_images`, `key` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market listing acme-market weather --key ~/keys/acme-market.key --description DESCRIPTION.md --category productivity --icon icon.svg --screenshot forecast.png "The week ahead" --screenshot radar.webp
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
printed as `✗ the market folder — <n> problems` and the problems grouped by file, exit `1`.

## `epicstaff-store market revoke`

Usage: `epicstaff-store market revoke <directory> <plugin> --key <secret key> (--version <version>... | --all-versions) --reason <text> [--replacement <version>] [--valid-for-days <days>] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `<plugin>` | The id of the plugin. It may be one the index no longer lists |
| `--key <secret key>` | Required. A key that may publish in the market: an active signing key, or, while the market [rotates its key](#epicstaff-store-market-rotate-key), only the retiring key (exit `2` otherwise) |
| `--version <version>` | A version to revoke, repeated for each. Versions compare as SemVer, build metadata aside. Give `--version` or `--all-versions`, not both (exit `2` otherwise) |
| `--all-versions` | Revoke every version of the plugin, published or not (`"versions": "*"`) |
| `--reason <text>` | Required. Why, in plain text of 1–200 characters with no control character. It is shown to the SuperAdmins of every EpicStaff that runs a revoked version |
| `--replacement <version>` | A stable version of the plugin this market lists, and does not revoke, to update to instead. Not with `--all-versions` (exit `2`) |
| `--valid-for-days <days>` | Days until the index expires, 1–365. Default `30` |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `id`, `versions`, `all_versions`, `revocations_sequence`, `index_sequence`, `notes`, `key` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market revoke acme-market weather --key ~/keys/acme-market.key --version 0.7.0 --reason "Sends the API key in its query string. Fixed in 0.7.1." --replacement 0.7.1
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
A version that is not SemVer, or a reason that breaks the rules, is printed as
`✗ the market folder — <n> problems` and the problems grouped by file, exit `1`.

## `epicstaff-store market set-access`

Usage: `epicstaff-store market set-access <directory> --key <secret key> --access public|token [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `--key <secret key>` | Required. A key that may publish in the market, as for [`market add`](#epicstaff-store-market-add) (exit `2` otherwise) |
| `--access public` or `--access token` | Required. `token` says that the market's host asks for a read token on every request but images; `public` that it does not |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `name`, `access`, `key` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market set-access acme-market --key ~/keys/acme-market.key --access token
```

It sets `access` in `market.json` and signs it again; nothing else changes. It prints
`market '<name>' access: <access>`, `key id: <key id>` and `fingerprint: <fingerprint>`.
`access` only tells EpicStaff and people what to expect: the host's own configuration is what
asks for the token ([Make the market private](../how-to/publish-a-market.md#make-the-market-private)).

## `epicstaff-store market rotate-key`

Usage: `epicstaff-store market rotate-key <directory> --key <secret key> --new-public-key <public key> [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `--key <secret key>` | Required. The key the market signs with now: an active signing key (exit `2` otherwise) |
| `--new-public-key <public key>` | Required. The new key's public key in its one-line form (`RW…`, the last line of its `.pub` file). Its secret key is not needed until [`market finish-rotation`](#epicstaff-store-market-finish-rotation). A malformed key is exit `2` |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `retiring` and `new` (each `{"key_id", "fingerprint"}`), `next_command` (the `finish-rotation` to run once confirmed) |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market rotate-key acme-market --key ~/keys/acme-market.key --new-public-key RWQ26xzBvuYCs6QyA7tMXo/Ic2/YPSu3Cp7HWalI3hDYeyD1QQT6ej1R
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

## `epicstaff-store market finish-rotation`

Usage: `epicstaff-store market finish-rotation <directory> --key <secret key> [--valid-for-days <days>] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder. Exit `2` when it is not a market |
| `--key <secret key>` | Required. The new key's secret key: the key `market.json` lists as `active` during the rotation (exit `2` otherwise) |
| `--valid-for-days <days>` | Days until the index expires, 1–365. Default `30` |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `key`, `retired` (keys), `resigned_packages`, `index_sequence` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market finish-rotation acme-market --key ~/keys/acme-market-2.key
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

## `epicstaff-store market check`

Usage: `epicstaff-store market check <directory> [--public-key <public key>] [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `<directory>` | The market folder |
| `--public-key <public key>` | The market key EpicStaff pinned, in its one-line form (`RW…`). Without it, `market.json` must verify with a key it lists itself. A malformed key is exit `2` |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `name`, `index_sequence`, `plugins`, `versions`, `revocations_sequence`, `key`, `rotating` (`{"retiring": [keys], "new": [keys]}` or `null`), `notes`. A failed check is `market_invalid`, each problem in `details.problems` |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
epicstaff-store market check acme-market --public-key <market public key>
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
| `✓ valid: market '<name>', index sequence <n> (<p> plugins, <v> versions), revocations sequence <m>`, `key id: <key id>`, `fingerprint: <fingerprint>` | `0` | Every check passed; the key is the one that signed `market.json`. While the market rotates its key, a line `rotating: retiring key <key id> (<fingerprint>), new key <key id> (<fingerprint>)` follows, and a `note: <text>` line for an index or `revocations.json` signed with a key other than the retiring one: valid, but an EpicStaff that has not confirmed that key refuses the market until it does |
| `✗ <directory> is invalid — <n> problems`, then the problems | `1` | A check failed. `loc` is a file (`index.json.minisig` for its signature), a rule in a file (`index.plugins[0].summary`), or a package's or an image's path |

## `epicstaff-store market schema`

Usage: `epicstaff-store market schema --out-dir <directory> [--json] [--no-input]`

| Argument | Meaning |
|---|---|
| `--out-dir <directory>` | Required. Where to write `market.schema.json`, `index.schema.json` and `revocations.schema.json`; made if missing. Exit `2` when it cannot be written |
| `--json` | Print one [JSON document](#json-output); `data`: `directory`, `schemas` (file name to schema) |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

```bash
uv run --frozen --project src/store_cli epicstaff-store market schema --out-dir docs/plugins/reference/market
```

It prints `wrote <file>` for each. The [published schemas](market-protocol.md) are generated this
way.

## `epicstaff-store describe`

Usage: `epicstaff-store describe [--guide] [--json] [--no-input]`

Describes every command for an agent, from the version you run: its arguments are read from the
parser itself; what it prints in `data`, whether it uses the network or may need a person, and
its events are declared beside each command. No network.

| Argument | Meaning |
|---|---|
| `--guide` | Print the guide for agents shipped with this tool instead: how to call it, read its output and exit codes, and what only a person may do. With `--json`, `data`: `guide` (its Markdown text) |
| `--json` | Print one [JSON document](#json-output); `data` is the description below |
| `--no-input` | Accepted like every command's; `describe` never asks |

Without `--json` it prints one row per command (whether it uses the network, whether it may need
a person, its required arguments) and the exit codes. With `--json`, `data` holds:

| Field | What it holds |
|---|---|
| `program`, `version`, `format` | This tool, its version, and the description's format, `1`. Fields may be added without a new format |
| `output` | The shape of the result document and of the [events](#progress-events) |
| `prompts` | When a value left out is [asked for](#asking-for-a-value-left-out), and when it is a usage error instead |
| `exit_codes` | `{"exit_code", "meaning"}` for `0`–`7` |
| `error_codes` | `{"code", "exit_code", "meaning"}`: the codes of the [commands that work on this machine](#json-output) |
| `market_error_codes` | The same for this tool's codes of the [market service commands](#output-and---json); a market may answer with codes of its own |
| `warning_codes` | `{"code", "command", "meaning"}`: the `data.warnings` codes |
| `events` | `{"event", "fields", "commands", "meaning"}` for each [event](#progress-events) |
| `commands` | One entry per command, below |

A command is `{"command", "usage", "help", "arguments", "network", "needs_person", "events",
"data"}`: `command` such as `market dev upload`; `usage` its usage line; `network` whether it may
use the network; `needs_person` `never`, `sometimes` (it may exit `6`: a market may ask for a
person's confirmation, or a token's request may need one) or `always` (only a person can run it:
it asks for a password, a code or a secret at the terminal); `events` the events it may report;
`data` the fields of its `--json` `data`. Each argument is `{"name", "flags", "positional",
"required", "kind", "multiple", "choices", "default", "help", "prompt", "secret"}`: `kind` is
`flag`, `path`, `file`, `directory`, `new_path`, `choice`, `number`, `text` or `secret`; `prompt`
the question asked when it is left out, or `null`.

```bash
epicstaff-store describe --json
epicstaff-store describe --guide
```

## Market service commands

A market service (es-marketplace) has a console for its developers and administrators.
`epicstaff-store market login|logout|whoami|profiles|account|dev|admin` does everything that
console does, from a terminal, for a person or for an agent such as Claude Code. Every command
calls the market's CLI API, `/api/cli/*`, which serves the console's own routes: the market
decides what each credential may do, never this tool.

| Group | What it covers |
|---|---|
| [`market login`](#epicstaff-store-market-login), [`logout`](#epicstaff-store-market-logout), [`whoami`](#epicstaff-store-market-whoami), [`profiles`](#epicstaff-store-market-profiles) | The credentials this machine keeps |
| `market account ...` | Your own account, as a developer or an administrator: [setup](#epicstaff-store-market-account-setup), [password](#epicstaff-store-market-account-password), [display name](#epicstaff-store-market-account-name-set), [two-factor sign-in](#epicstaff-store-market-account-two-factor-enable), [CLI sessions](#epicstaff-store-market-account-sessions-list), [pending actions](#epicstaff-store-market-account-pending-list) |
| `market dev ...` | A developer's [plugins](#epicstaff-store-market-dev-plugins-list), [plugin ids](#epicstaff-store-market-dev-plugin-ids-register), [uploads](#epicstaff-store-market-dev-upload) and [builds](#epicstaff-store-market-dev-builds-submit), [signing keys](#epicstaff-store-market-dev-keys-register), [tokens](#epicstaff-store-market-dev-tokens-create), [Store pages](#epicstaff-store-market-dev-listing-draft) and [deprecations](#epicstaff-store-market-dev-versions-deprecate). Not [`epicstaff-store dev`](#epicstaff-store-dev), which runs a backend on your machine |
| `market admin ...` | An administrator's [releases](#epicstaff-store-market-admin-releases-approve), [developers](#epicstaff-store-market-admin-developers-invite), [moderation](#epicstaff-store-market-admin-moderation-log), [plugins](#epicstaff-store-market-admin-plugins-block), [administrators](#epicstaff-store-market-admin-admins-add), [Store pages](#epicstaff-store-market-admin-pages-approve), [check exceptions](#epicstaff-store-market-admin-check-exceptions-add), [review policy](#epicstaff-store-market-admin-review-policy-set), [market access and read tokens](#epicstaff-store-market-admin-market-access) and [admin tokens](#epicstaff-store-market-admin-tokens-create) |

**Moved, with no alias:** `market upload` is [`market dev upload`](#epicstaff-store-market-dev-upload),
`market upload-status` is [`market dev builds status`](#epicstaff-store-market-dev-builds-status),
and `market key-proof` is [`market dev keys proof`](#epicstaff-store-market-dev-keys-proof);
[`market dev keys register`](#epicstaff-store-market-dev-keys-register) does the challenge, the
proof and the registration in one step. `market login` signs in with a password now; keep a token
with `--token-stdin`.

To drive a market from CI or an agent, see [Drive a market from an agent or
CI](../how-to/drive-a-market-from-an-agent.md).

### Common options

Every market service command but `profiles` and `dev keys proof` takes:

| Option | Meaning |
|---|---|
| `--market <url>` | The market's address, its origin alone, such as `https://market.example.com`. Default: `EPICSTAFF_MARKET_URL`, then the default market `login` kept. `https://`, or `http://` for a market on this machine (`localhost`, `127.0.0.1`, `[::1]`); `http://` to any other host (a LAN address, `host.docker.internal`, `*.local`) is refused. Without a scheme, `localhost:8090` is `http://localhost:8090` and `market.example.com` is `https://market.example.com` |
| `--insecure` | Skip TLS certificate checks for this run, for a market you run behind a private certificate authority. `EPICSTAFF_STORE_INSECURE=1` (`true`, `yes`) does the same. Never kept. See [Certificate checks off](#certificate-checks-off) |
| `--profile <name>` | The kept credential to use. Default: `EPICSTAFF_MARKET_PROFILE`, then the market's default profile |
| `--json` | Print exactly one JSON document on standard output ([Output](#output-and---json)); `EPICSTAFF_STORE_OUTPUT=json` does the same |
| `--no-input` | Never ask at the terminal: a value left out is a usage error (exit `2`), a password or code a person must give exits `6`, at once. Also implied by `--json`, a non-empty `CI` and a standard input that is not a terminal ([Asking for a value left out](#asking-for-a-value-left-out)) |

A command that lists takes `--page <n>` or `--all` (every page, as one `{"count", "results"}`).
A command that may become a [pending action](#pending-actions) takes `--wait` and
`--wait-timeout <minutes>` (1–1440, default `30`).

### Certificate checks off

A market behind a private certificate authority, such as a development server, fails every
connection with `CERTIFICATE_VERIFY_FAILED`. For one run, `--insecure` (or the environment
variable `EPICSTAFF_STORE_INSECURE=1`, `true` or `yes`) turns the checks off for every connection
to the market, downloads and uploads included. It may also come before the command
(`epicstaff-store --insecure market whoami`); it changes nothing for a command that does not
connect to a market. `epicstaff-store --insecure` alone opens the terminal UI with the checks
off, as the variable does, and the UI's header says `TLS CHECKS OFF` while they are off.

Anyone between you and the market can then read and change the traffic, your credential
included. Use it only against a market you run. It is never kept in a profile or the UI's
state: every run opts in again, and every run that connects says so once, on standard error:

```text
warning: TLS certificate checks are off (--insecure / EPICSTAFF_STORE_INSECURE); anyone between you and https://market.example.com can read and change this traffic
```

With `--json` it is a `note` event, and standard output stays the one JSON document. The rule
for `http://` is unchanged.

### Credentials and profiles

A market gives three kinds of bearer credential:

| Kind | Prefix | Who | How you get it | What it reaches |
|---|---|---|---|---|
| CLI session | `esm_cs_` | You, in person | [`market login`](#epicstaff-store-market-login): e-mail, password and, when two-factor sign-in is on, a code | Everything the console lets your account do. Lasts the hours the market sets (12 by default, at most 24) and is never refreshed: sign in again. At most 10 per account; an 11th ends the oldest. Listed in [`market account sessions list`](#epicstaff-store-market-account-sessions-list) |
| Developer API token | `esm_dt_` | CI, an agent | [`market dev tokens create`](#epicstaff-store-market-dev-tokens-create) or the console | What its scopes name, optionally only for named plugins. 1–365 days |
| Admin API token | `esm_at_` | An agent, a dashboard | [`market admin tokens create`](#epicstaff-store-market-admin-tokens-create) or the console | What its scopes name. 1–90 days |

A scope is `area:level`. `read` looks; `write` acts directly; `request` turns a human-only action
into a [pending action](#pending-actions) for the token's owner to approve. `write` and `request`
each include `read`. No token ever manages keys, tokens, the password, the display name, two-factor
sign-in or CLI sessions.

| Area | Developer token | Admin token |
|---|---|---|
| `plugins` (plugin ids, the App page) | `read`, `write` | `read` |
| `builds` (upload, build views, submit, withdraw) | `read`, `write` | `read` |
| `listing` (Store page drafts and media; listed and deprecation are human-only) | `read`, `write`, `request` | `read` |
| `reviews` (releases, findings, package views; approve, reject) | — | `read`, `request` |
| `moderation` (blocks, bans, revocations, developers' keys and tokens) | — | `read`, `request` |
| `developers` (developer accounts; invite, rename, setup link, reset, block) | — | `read`, `request` |
| `governance` (administrators, review policy, check exceptions, market access, read tokens) | — | `read`, `request` |

**Where they are kept.** `market login` keeps a credential per market origin and profile name, in
`$XDG_CONFIG_HOME/epicstaff-store/market-credentials.json` (`~/.config/...` when
`XDG_CONFIG_HOME` is not set), or `%APPDATA%\epicstaff-store\market-credentials.json` on
Windows:

```json
{"version": 2, "default_market": "https://market.example.com",
 "markets": {"https://market.example.com": {"default_profile": "dev",
   "profiles": {"dev": {"kind": "cli_session", "secret": "esm_cs_...",
                        "account": {"id": "...", "email": "alice@example.com", "role": "developer"},
                        "label": "epicstaff-store on laptop", "expires_at": "...", "saved_at": "..."}}}}}
```

The directory is made `0700` and the file is written `0600`, all at once, never through a
symbolic link. On Linux and macOS a file another user may read or write, or that is not yours,
is refused, as ssh does: revoke its tokens and end its sessions if someone else may have read
them, then `chmod 600` it or log in again. The origin is lower-cased and a default port dropped,
so `https://Market.Example.com:443/` and `https://market.example.com` are the same market. A CLI
session past its expiry is dropped when the file is read. A file from an earlier
`epicstaff-store` (one token per market) is refused with exit `4`: `market login` replaces it.
There is no OS keyring.

A person with an administrator account and a developer account keeps two profiles, for example
`market login --profile admin` and `market login --profile dev`, and picks one with `--profile`.
The first profile kept for a market is its default, and the first market the file's default;
`login --default` makes the new one both.

**How a credential is sent.** Only `https://` is spoken (or `http://` to `localhost`,
`127.0.0.1` or `[::1]`); the credential goes only to the origin it was kept for, as
`Authorization: Bearer`; a redirect is never followed; no cookie is kept or sent; the credential
is never printed, and log records of `httpx` and `httpcore` have every `esm_` secret masked.

### Environment variables

| Variable | Meaning |
|---|---|
| `EPICSTAFF_MARKET_URL` | The market, when `--market` is not given. Read as `--market` is: `http://` only for a market on this machine, a scheme added when there is none |
| `EPICSTAFF_MARKET_PROFILE` | The profile, when `--profile` is not given |
| `EPICSTAFF_MARKET_TOKEN` | A credential of any kind (`esm_cs_`, `esm_dt_`, `esm_at_`, told apart by its prefix) used instead of a kept one, for every market. Never written anywhere: set it from a secret in CI |

### Output and `--json`

Without `--json`, the market's answer is printed for a person on standard output: a list as a
table, anything else as `key: value` lines, nested ones indented; notes and the `Next:` command
go to standard error ([Output for a person](#output-for-a-person)). Text from the market is
printed without its control characters, so an answer cannot drive the terminal.

```
VERSION  STATE      UPLOADED     CHECKS      RELEASE ID
0.7.0    ready      today 14:02  ✓ 6/6       0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f
0.6.0    failed     Dec 1 18:40  ✗ 2 failed  c1d2e3f4-a5b6-4c7d-8e9f-0a1b2c3d4e5f
2 builds · page 1 of 1
```

Each list shows the columns a person needs, its times short and in local time (`today 14:02`,
`Dec 3 18:40`, `Nov 18 2025` for another year), and `CHECKS` as the check kinds that passed, or
how many failed. An id is never cut: on a narrow terminal free text narrows first, then columns
other than the id are left out. The footer says how many there are and which page this is:
`--page` for the next one, `--all` for every page. `--json` has every field.

With `--json`, a command prints exactly one JSON document on standard output (characters
outside ASCII escaped):

```json
{"ok": true, "data": <the market's JSON, unchanged>}
{"ok": false, "error": {"code": "scope_missing", "message": "...", "status": 403,
                        "retry_after": null, "details": {"scope": "builds:write"}}, "exit_code": 5}
```

`code` is the market's error code, or one of this tool's: `usage`, `not_signed_in`,
`unreachable`, `market_not_https`, `redirect`, `answer_invalid`, `human_confirmation_required`, `outcome_unknown`,
`pending_action_rejected` (`_failed`, `_cancelled`, `_expired`, and `_approved` when it
was approved but its run answered other than 2xx, exit `1`), `build_failed`,
`build_rejected`, `package_invalid`, `signature_invalid`. A wrong option is the `usage` document,
exit `2` ([JSON output](#json-output)). `EPICSTAFF_STORE_OUTPUT=json` stands for `--json`.
[`describe --json`](#epicstaff-store-describe) lists this tool's codes as `market_error_codes`,
with their exit codes; the market may answer with others. Upload, `--wait` and pending actions
report [progress events](#progress-events) on standard error.

Nothing secret is printed, apart from: a token just created (once, unless `--save-as`), a setup
link just issued, and read tokens just created. A new two-factor secret and recovery codes go to
the terminal only.

### Exit codes of the market service commands

| Code | Meaning | When |
|---|---|---|
| `0` | Done | Also: a token's request became a pending action (without `--wait`) |
| `1` | Refused | A 4xx none of the rows below covers (`not_found`, `invalid_*`, conflicts, `confirmation_failed`, `too_many_pending_actions`, `not_pending`, `pending_action_expired`), a package or rule problem, an answer from the market this tool cannot use (`answer_invalid`, `answer_not_json`, `challenge_mismatch`), a market without versions (`versions_unsupported`), a plugin id typed otherwise for `plugins remove` (`plugin_id_mismatch`). With `--wait`: the build failed or was rejected; the pending action was rejected, failed, cancelled or expired, or approved but its run did not succeed (`pending_action_approved`) |
| `2` | Usage | A bad option, a missing file, an output that exists, an unusable credentials file, an `https://` market address whose server answers plain http (`market_not_https`: for a market on this machine, give `http://localhost:<port>`) |
| `3` | Outcome unknown | `--wait` ended before a decision |
| `4` | Sign in | Nothing kept for the market, a file from an earlier version, or a 401: `token_invalid`, `token_expired`, `token_revoked`, `developer_blocked`, `session_expired`, `invalid_credentials`, `invalid_code` |
| `5` | Not permitted | `forbidden`, `scope_missing`, `personal_sign_in_required`, `plugin_not_in_token`, `two_factor_enrollment_required`, `two_factor_required_for_cli_decisions` |
| `6` | A person must confirm | `human_decision_required` (a token without the area's `request` scope), `confirmation_required`, or this tool needed to ask at a terminal and had none, or `--no-input`. The error's `details.command` is the command for a person to run |
| `7` | Try later | Unreachable, a 5xx, a 429 (`retry_after` in the JSON) |

### Human-only actions and confirmations

Some actions are a person's decision and never a token's alone: every administrator's decision
(approve, reject, revoke, block, ban, lift, invite, renames, setup links, resets, administrator
changes, check exceptions, the review policy, page decisions, market access, read tokens), and a
developer's listed switch and deprecations. Registering a key and creating a token are confirmed
on every channel.

- Your password and code are read **only from the terminal** (`/dev/tty`, or the console on
  Windows): never from an option, an environment variable or standard input. That keeps such a
  command from being scripted by accident; the market enforces the rule on its side too.
- From a CLI session, an administrator's decision asks for the password and a current two-factor
  code. Two-factor sign-in must be on (`two_factor_required_for_cli_decisions`, exit `5`).
- With no terminal, or with `--no-input`, the command exits `6` with
  `human_confirmation_required` and the command to run in `details.command`: an agent hands it to
  the person.

### Pending actions

A token with an area's `request` scope (`listing:request`, `reviews:request`, ...) that runs a
human-only command does not get a refusal: the market checks the request as if it ran it, then
keeps it as a **pending action** for the token's owner, and answers `202`:

```json
{"ok": true, "data": {"pending_action": {"id": "...", "status": "pending", "summary": "POST /releases/<id>/approve",
                                         "expires_at": "...", "status_url": "/api/cli/pending-actions/..."}}}
```

The command exits `0`, and standard error says how its owner approves it. With `--wait` it
follows the action every 5 seconds, backing off to 30: exit `0` when it was approved and ran
successfully, `1` when it was rejected, cancelled, expired or failed when it ran, `3` when it is
still pending at `--wait-timeout`.

Only the token's owner decides, in the console's **Pending actions** page or with
[`market account pending approve`](#epicstaff-store-market-account-pending-approve) (password
and code at the terminal) or [`reject`](#epicstaff-store-market-account-pending-reject). The
approved request runs as the owner, through the same route. An action expires after 24 hours; an
account has at most 20 pending. The token that asked can read
([`pending show`](#epicstaff-store-market-account-pending-show)) and
[`cancel`](#epicstaff-store-market-account-pending-cancel) its own.

A token without the area's `request` scope gets `human_decision_required`, exit `6`.

## `epicstaff-store market login`

Usage: `epicstaff-store market login [--email <email>] [--label <label>] [--default] [--token-stdin] [--token] [common options]`

Sign in to a market service with your e-mail, password and code (a CLI session for hours), or keep an API token for it.

| Argument | Meaning |
|---|---|
| `--email <email>` | Your account's e-mail address (default: asked at the terminal) |
| `--label <label>` | The CLI session's name in your account's session list (default: epicstaff-store on `<this computer's name>`) |
| `--default` | Make this market and profile the ones commands use when none is named |
| `--token-stdin` | Keep an API token (esm_dt_ or esm_at_) read from standard input, instead of signing in |
| `--token` | Keep an API token, asked at the terminal without echoing it |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** No credential. **Calls:** `POST /api/cli/session`, `POST /api/cli/session/two-factor`, `GET /api/cli/whoami`.

Without `--token-stdin` or `--token` it asks at the terminal for your e-mail (unless `--email`), your password and, when two-factor sign-in is on, a code, and keeps the CLI session it gets ([Credentials and profiles](#credentials-and-profiles)). A session lasts the hours the market sets (12 by default), is never refreshed, and is listed in `market account sessions list`. With `--token-stdin` or `--token` it checks the token with `GET /api/cli/whoami` and keeps it. Run without a terminal and without `--token-stdin`, it exits `6`. The secret is never printed.

## `epicstaff-store market logout`

Usage: `epicstaff-store market logout [--all] [common options]`

End the CLI session on the market and forget it here; a token is only forgotten.

| Argument | Meaning |
|---|---|
| `--all` | Every profile kept for the market |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Any credential: a CLI session or a token. **Calls:** `DELETE /api/cli/session`.

A CLI session is ended on the market (`DELETE /api/cli/session`), then forgotten here; when the market cannot be reached it is kept, exit `7`, so you can run `logout` again. A token is only forgotten: it works until it expires, so revoke it (`market dev tokens revoke`, `market admin tokens revoke`, or the console) when it should stop now.

It works on what this machine keeps (the profile `--profile` names, else the market's default), even when `EPICSTAFF_MARKET_TOKEN` is set: that variable is never kept, so there is nothing to forget, and a note says it is still used.

## `epicstaff-store market whoami`

Usage: `epicstaff-store market whoami [common options]`

Ask the market who the credential belongs to and what it may do.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Any credential: a CLI session or a token. **Calls:** `GET /api/cli/whoami`.

Prints the account, the credential (kind, label, scopes, plugin restriction, expiry), the capabilities it holds, two-factor state and the market. An agent reads `capabilities` to know what it may do; a name starting with `human_only:` or `decision:` is a [pending action](#pending-actions) for a token.

## `epicstaff-store market view`

Usage: `epicstaff-store market view <NAME> [<ID>] [common options]`

Read one screen of the market in one request: what the [terminal UI](#the-terminal-ui) shows in a
pane or a tab.

| Argument | Meaning |
|---|---|
| `NAME` | `account`, `keys`, `plugins` or `review` |
| `ID` | With `plugins`: one plugin's id. With `review`: one release's id. The others take none |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Any credential; each part needs what its own command needs. **Calls:** `GET /api/cli/views/<NAME>[/<ID>]`.

Prints `{"view", "generated_at", ...parts}`. Each part is exactly what its own command prints as
JSON for the same credential:

| View | Parts |
|---|---|
| `account` | `profile` ([`market whoami`](#epicstaff-store-market-whoami)), `two_factor`, `sessions`, `pending_actions`, `tokens` (the developer's, or an administrator's own) |
| `keys` | `keys` |
| `plugins` | `plugins`, `plugin_ids` |
| `plugins <ID>` | `plugin` (with its `versions` and `attention`), `builds` (their first page), `listing` |
| `review` | `releases` awaiting review (their first page), `page_reviews` |
| `review <ID>` | `release` |

A part the credential may not read (a token without that scope) is left out. The first part is
the view's subject: when it is refused, so is the view, with its code (`market view plugins
<unknown>` is `not_found`, `market view review` for a developer is `forbidden`). A market older
than views answers `/views/account` with `404 not_found`; the command then reads each part from its
own endpoint and prints the same document.

## `epicstaff-store market profiles`

Usage: `epicstaff-store market profiles [--json] [--no-input]`

List the markets and profiles kept on this machine, without their secrets (no network).

Also takes `--json` ([Output](#output-and---json)) and `--no-input`.

**Who:** Nothing is sent: it works on this machine only.

Lists the markets and profiles kept, which is each market's default, and each profile's kind, account, label and expiry. Never a secret.

## `epicstaff-store market account setup`

Usage: `epicstaff-store market account setup [<LINK>] [common options]`

Set up a new account from its one-time setup link, choosing its password.

| Argument | Meaning |
|---|---|
| `<LINK>` | The setup link (`https://<market>/setup#<token>`) or its token; asked at the terminal when left out, which keeps it out of your shell history |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** No credential. **Calls:** `POST /api/cli/account-setup/inspect`, `POST /api/cli/account-setup`.

Opens a one-time setup link as the console's setup page does: it names the account the link is for, asks for the new password twice at the terminal, and sets it. The market's address comes from the link; `--market` must agree with it when given. Then sign in with `market login`.

## `epicstaff-store market account password`

Usage: `epicstaff-store market account password [common options]`

Change your password (asked at the terminal).

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. It works while the market requires you to set up two-factor sign-in. **Calls:** `PUT /api/cli/account/password`.

Asks for the current password and the new one twice, at the terminal. Every other session of the account ends.

## `epicstaff-store market account name set`

Usage: `epicstaff-store market account name set <NAME> [common options]`

Change your display name (developers).

| Argument | Meaning |
|---|---|
| `<NAME>` | The new display name |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `PUT /api/cli/account/display-name`.

Prints the name the market kept. It is 1 to 64 characters with no control characters, trimmed by the market: `invalid_display_name` (exit `1`) otherwise. An administrator account has no display name: the market refuses it with `403`.

## `epicstaff-store market account two-factor status`

Usage: `epicstaff-store market account two-factor status [common options]`

Whether two-factor sign-in is on.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. It works while the market requires you to set up two-factor sign-in. **Calls:** `GET /api/cli/account/two-factor`.

## `epicstaff-store market account two-factor enable`

Usage: `epicstaff-store market account two-factor enable [common options]`

Turn two-factor sign-in on: shows the secret and recovery codes on the terminal only.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. It works while the market requires you to set up two-factor sign-in. **Calls:** `POST /api/cli/account/two-factor`, `POST /api/cli/account/two-factor/confirm`.

Needs a terminal: the secret and the `otpauth://` address, then the ten recovery codes, are written to the terminal only, never to standard output or the `--json` document, which says `{"enabled": true, "recovery_codes_shown": true}`. It asks for a code from your app and your password. Every other session of the account ends.

## `epicstaff-store market account two-factor disable`

Usage: `epicstaff-store market account two-factor disable [common options]`

Turn two-factor sign-in off.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. It works while the market requires you to set up two-factor sign-in. **Calls:** `DELETE /api/cli/account/two-factor`.

Asks for your password and a code at the terminal.

## `epicstaff-store market account sessions list`

Usage: `epicstaff-store market account sessions list [common options]`

List your active CLI sessions.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. It works while the market requires you to set up two-factor sign-in. **Calls:** `GET /api/cli/account/cli-sessions`.

## `epicstaff-store market account sessions end`

Usage: `epicstaff-store market account sessions end [<ID>] [--all] [common options]`

End one CLI session, or all of them.

| Argument | Meaning |
|---|---|
| `<ID>` | The session to end |
| `--all` | Every CLI session, this one too |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. It works while the market requires you to set up two-factor sign-in. **Calls:** `DELETE /api/cli/account/cli-sessions/{id}`, `DELETE /api/cli/account/cli-sessions`.

Ends one CLI session by its id (from `sessions list`), or with `--all` every one, the one you use included.

## `epicstaff-store market account pending list`

Usage: `epicstaff-store market account pending list [--status <pending|all>] [common options] [--page <n> | --all]`

List your pending actions.

| Argument | Meaning |
|---|---|
| `--status <pending|all>` | Pending only (default), or every action of the last days |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** Your personal sign-in (a CLI session) only, never a token. Not while two-factor enrolment is required. **Calls:** `GET /api/cli/account/pending-actions`.

With `--status all`, decided actions too.

## `epicstaff-store market account pending show`

Usage: `epicstaff-store market account pending show <ID> [common options]`

Show a pending action; its request body to its owner only.

| Argument | Meaning |
|---|---|
| `<ID>` | The pending action's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Its owner's CLI session, or the token that asked for it; anyone else gets `not_found`. The stored request body is shown to the owner only. **Calls:** `GET /api/cli/pending-actions/{id}`.

## `epicstaff-store market account pending approve`

Usage: `epicstaff-store market account pending approve <ID> [common options]`

Approve a pending action: it runs as you (needs your password and a code).

| Argument | Meaning |
|---|---|
| `<ID>` | The pending action's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. Asks for your password and a two-factor code at the terminal (two-factor sign-in must be on). The action then runs as you, through the same route it asked for. **Calls:** `POST /api/cli/pending-actions/{id}/approve`.

Prints the action with its `result`: the status and body the route answered when it ran as you. An action that ran but failed is exit `1`.

## `epicstaff-store market account pending reject`

Usage: `epicstaff-store market account pending reject <ID> [common options]`

Reject a pending action: nothing runs.

| Argument | Meaning |
|---|---|
| `<ID>` | The pending action's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. No confirmation: nothing runs. **Calls:** `POST /api/cli/pending-actions/{id}/reject`.

## `epicstaff-store market account pending cancel`

Usage: `epicstaff-store market account pending cancel <ID> [common options]`

Cancel a pending action (its owner, or the token that asked).

| Argument | Meaning |
|---|---|
| `<ID>` | The pending action's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Its owner's CLI session, or the token that asked for it. **Calls:** `POST /api/cli/pending-actions/{id}/cancel`.

## `epicstaff-store market dev plugins list`

Usage: `epicstaff-store market dev plugins list [common options]`

List your plugins.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `plugins:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins`.

## `epicstaff-store market dev plugins show`

Usage: `epicstaff-store market dev plugins show <PLUGIN> [common options]`

Show a plugin's App page: versions, builds.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `plugins:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}`.

A market that keeps versions adds `versions` (as [`versions list`](#epicstaff-store-market-dev-versions-list) lists them) and `attention`: the one thing that needs you now, or null. Its `kind` is one of `blocked`, `build_failed`, `version_rejected`, `version_cannot_be_published`, `page_changes_requested`, `draft_without_build` and `version_in_review`, and a newer market may add kinds: read its `message`.

## `epicstaff-store market dev plugins remove`

Usage: `epicstaff-store market dev plugins remove <PLUGIN> [common options]`

Remove a plugin from the market: you type its id again, then your password and two-factor code; never with a token. Installed copies keep working; the id stays yours and counts toward your limit of plugin ids.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in only. A token can never remove a plugin, nor ask for it as a pending action: `personal_sign_in_required`, exit `5`, before anything is asked or sent, with `details.command` for a person to run. Asks at the terminal for the plugin id typed again, then your password and a two-factor code: the market takes this decision from the CLI only with two-factor sign-in on (`two_factor_required_for_cli_decisions`, exit `5`: turn it on with [`market account two-factor enable`](#epicstaff-store-market-account-two-factor-enable), or remove the plugin in the console). With no terminal, `--json` or `--no-input` it exits `6`. **Calls:** `POST /api/cli/developer/plugins/{id}/removal` with `plugin_id` and `confirm`. **Data:** `id`, `removed_at`.

An id typed otherwise is refused here, before your password is asked or anything is sent: `plugin_id_mismatch`, exit `1`. The plugin leaves the market's index as a blocked plugin does: EpicStaff deployments that installed it keep their version, get no update offers, and still get its revocations. It is gone from the Store and from your plugins, every read of it answers `404`, and the market refuses uploads to its id, which stays yours and still counts toward your [limit of plugin ids](#epicstaff-store-market-dev-plugin-ids-list); only a market administrator restores it, or frees the id of a plugin that was never published. An unsent Store page draft is discarded.

The market's refusals, each printed with what to do: `version_in_review` (`409`: a version is in review, withdraw it first), `page_in_review` (`409`: a Store page change is in review), `already_removed` (`409`), `confirmation_failed` (`403`, exit `1`: the password or the code was not accepted), `two_factor_required_for_cli_decisions` (above).

## `epicstaff-store market dev plugin-ids list`

Usage: `epicstaff-store market dev plugin-ids list [common options]`

List the plugin ids registered to you, and how many of the market's limit you hold (removed ids count).

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `plugins:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugin-ids`. **Data:** `results` (`id`, `registered_at`, `current_version`), `held` and `limit`.

A market caps how many plugin ids a developer holds (`limit`, 25 by default). `held` counts every id you hold, those of plugins you removed too, which `results` does not list; a note says `you hold 3 of 25 plugin ids (removed ones count)`. A market older than counting removed ids sends no `held`: the note then counts the ids listed.

## `epicstaff-store market dev plugin-ids register`

Usage: `epicstaff-store market dev plugin-ids register <ID> [common options]`

Register a plugin id to you.

| Argument | Meaning |
|---|---|
| `<ID>` | The manifest's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `plugins:write` (or a higher level of that area). A token restricted to named plugins may not register an id (`plugin_not_in_token`). **Calls:** `POST /api/cli/developer/plugin-ids`.

At the limit the market answers `too_many_plugin_ids` (`409`, exit `1`); the message adds that removed ids count, and [`plugin-ids list`](#epicstaff-store-market-dev-plugin-ids-list) shows them.

## `epicstaff-store market dev releases list`

Usage: `epicstaff-store market dev releases list [--state <verifying|checking|ready|in_review|approved|published|failed|rejected>] [common options] [--page <n> | --all]`

List your releases.

| Argument | Meaning |
|---|---|
| `--state <verifying|checking|ready|in_review|approved|published|failed|rejected>` | Only this state |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases`.

## `epicstaff-store market dev upload`

Usage: `epicstaff-store market dev upload <PACKAGE> [--repository <url>] [--commit <sha>] [common options] [--wait [--wait-timeout <minutes>]]`

Upload a package you built and signed as a build.

| Argument | Meaning |
|---|---|
| `<PACKAGE>` | The signed .esplugin file |
| `--repository <url>` | Https:// repository you built from, published as declared (needs --commit) |
| `--commit <sha>` | The commit of --repository you built from |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area). A token restricted to named plugins uploads only those (`plugin_not_in_token`). **Calls:** `POST /api/cli/uploads`, `GET /api/cli/uploads/{id}`, and with `--wait` once at the end `GET /api/cli/developer/releases/{id}`.

Before anything is sent, the package is read with the rules EpicStaff applies at upload (a package that breaks one is refused with its problems grouped by file, exit `1`), and must carry a signature that names it (unsigned is exit `2`). When the package has an app but no `locks/spa/package-lock.json`, a `warning:` line says the market will block it. `--repository` and `--commit` (40 or 64 lower-case hexadecimal digits) go together and are published in the market's index as declared by you, not verified.

With `--wait` it asks for the build's state every 5 seconds, backing off to 30 (longer when the market answers `429` with a `Retry-After`), through `verifying`, `checking` and `approved`, until it is `ready` (exit `0`, with the `market dev versions create <plugin> <version> --build <id>` command to run: the version is the build's without its `+build` part), `in_review` or `published` (exit `0`), or `failed` or `rejected` (exit `1`). The wait ending before a decision is exit `3`: the timeout, 10 unanswered reads in a row, a refused status read, a state this tool does not know, or you stopping it; its last line is the `market dev builds status` command to follow it.

A decided build ends with its verdict on standard error, after the status lines: ready, in review or published with the check policy version, any steps that did not block (*Checks reduced*), the findings per check, why a person reviews it, the `versions create` command and the build's page in the market's console; `Check failed` with the blocking findings per check; `Failed` with the market's reason. Never with `--json`.

When standard error is an interactive terminal, without `--json` or `--no-input` and with `TERM` other than `dumb`, the upload shows a progress bar (bytes, rate, time left) and `--wait` one line redrawn in place, `Uploaded ─── Verifying ─── Checking ─── Ready`, with the time in the current step, instead of the `state:` lines. `NO_COLOR` turns its colours off; a terminal that is not UTF-8 gets ASCII symbols. Pipes, CI logs and `--json` get the plain lines.

The market's refusals: `signature_missing`, `signature_invalid`, `signature_comment_mismatch`, `package_invalid`, `invalid_declared_source` (400); `key_not_registered`, `key_not_yours`, `key_revoked`, `key_not_for_release`, `plugin_id_not_registered`, `uploads_not_allowed`, `plugin_not_in_token` (403); `package_already_uploaded`, `version_already_published`, `version_spent`, `origin_not_allowed_for_plugin`, `plugin_claimed_for_uploads` (409); `upload_too_large` (413); `too_many_uploads` (429, exit `7`); `session_expired` (401: the CLI session ended while the package was sent).

## `epicstaff-store market dev builds list`

Usage: `epicstaff-store market dev builds list <PLUGIN> [--state <verifying|checking|ready|in_review|approved|published|failed|rejected>] [common options] [--page <n> | --all]`

List a plugin's builds.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--state <verifying|checking|ready|in_review|approved|published|failed|rejected>` | Only this state |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}/builds`.

The columns are `VERSION`, `NUMBER` (the build's number among its version's builds: `2.1.0 (3)` is build 3 of 2.1.0), `STATE`, `UPLOADED`, `CHECKS`, `USED BY` (the version that chose it, and that version's state) and `RELEASE ID`. A market that does not number builds leaves `NUMBER` and `USED BY` as `-`.

## `epicstaff-store market dev builds show`

Usage: `epicstaff-store market dev builds show <ID> [common options]`

Show a build: state, checks, review.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}`.

## `epicstaff-store market dev builds log`

Usage: `epicstaff-store market dev builds log <ID> [--follow] [common options]`

Print a build's build log.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |
| `--follow` | Keep reading until the build log is finished |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}/build-log`.

With `--follow` it reads every 3 seconds until the log is finished. With `--json` it prints the lines once, at the end.

## `epicstaff-store market dev builds findings`

Usage: `epicstaff-store market dev builds findings <ID> [--kind <secrets|static_analysis|vulnerable_dependencies|licences|hidden_code|lockfiles>] [--blocking] [common options] [--page <n> | --all]`

List the findings of a build's checks.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |
| `--kind <secrets|static_analysis|vulnerable_dependencies|licences|hidden_code|lockfiles>` | One check's findings |
| `--blocking` | Only the findings that block the release |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}/findings`.

## `epicstaff-store market dev builds permissions`

Usage: `epicstaff-store market dev builds permissions <ID> [common options]`

Show what a build asks for, against the published version.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}/permission-diff`.

## `epicstaff-store market dev builds files`

Usage: `epicstaff-store market dev builds files <ID> [common options]`

List the files of a build's package.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}/package/files`.

## `epicstaff-store market dev builds file`

Usage: `epicstaff-store market dev builds file <ID> <PATH> [--out <file>] [--force] [common options]`

Print one text file of a build's package, or save it.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |
| `<PATH>` | The file's path in the package |
| `--out <file>` | The file to write; never the market's file name |
| `--force` | Replace --out if it exists |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}/package/file?path=`.

Without `--out` the file's text is printed with its control characters replaced (line breaks and tabs kept). With `--out` the text is written to that file only; it never replaces an existing file without `--force`.

## `epicstaff-store market dev builds diff`

Usage: `epicstaff-store market dev builds diff <ID> [common options]`

Show what changed in a build's package since the baseline.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/releases/{id}/package/diff`.

## `epicstaff-store market dev builds status`

Usage: `epicstaff-store market dev builds status <ID> [common options]`

Show an upload's state, as `upload --wait` does.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:read` (or a higher level of that area). **Calls:** `GET /api/cli/uploads/{id}`.

Prints `release:`, `plugin:` (with the build's number in brackets when the market sends `number`), `state:` and, when the market reports them, `failure:`, `checks:`, `review:` and `published at:`. The states are `verifying`, `checking`, `ready`, `in_review`, `approved`, `published`, `failed` and `rejected`.

## `epicstaff-store market dev builds submit`

Usage: `epicstaff-store market dev builds submit <ID> [common options]`

Deprecated, use [`versions submit`](#epicstaff-store-market-dev-versions-submit): submit a ready build for review. It still works, and prints a note saying so: the market makes or uses the draft version of the build's version, chooses the build and submits the version.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area). **Calls:** `POST /api/cli/developer/releases/{id}/submit`.

## `epicstaff-store market dev builds withdraw`

Usage: `epicstaff-store market dev builds withdraw <ID> [common options]`

Deprecated, use [`versions withdraw`](#epicstaff-store-market-dev-versions-withdraw): take a build out of review; its version is a draft again. It still works, and prints a note saying so.

| Argument | Meaning |
|---|---|
| `<ID>` | The build's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area). **Calls:** `POST /api/cli/developer/releases/{id}/withdraw`.

## `epicstaff-store market dev keys list`

Usage: `epicstaff-store market dev keys list [common options] [--page <n> | --all]`

List your signing keys.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `GET /api/cli/developer/keys`.

## `epicstaff-store market dev keys uploads`

Usage: `epicstaff-store market dev keys uploads <ID> [common options] [--page <n> | --all]`

List the uploads a key signed.

| Argument | Meaning |
|---|---|
| `<ID>` | The key's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `GET /api/cli/developer/keys/{id}/uploads`.

## `epicstaff-store market dev keys register`

Usage: `epicstaff-store market dev keys register --key <key> --purpose <production|development> --label <label> [common options]`

Register a public key: asks the market for a challenge, signs it with your secret key and confirms with your password and code.

| Argument | Meaning |
|---|---|
| `--key <key>` | Required. Unencrypted minisign secret key to register |
| `--purpose <production|development>` | Required. Production keys sign builds you submit; development keys are refused for uploads |
| `--label <label>` | Required. The key's name in your key list |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in only, confirmed with your password and, when two-factor sign-in is on, a code, both asked at the terminal. **Calls:** `POST /api/cli/developer/keys/challenge`, `POST /api/cli/developer/keys`.

Asks the market for a key-proof challenge, checks that it names this market, signs it with the secret key, and registers the public key with the proof, asking for your password and code at the terminal. Nothing needs pasting. For a password-protected key, use [`market dev keys proof`](#epicstaff-store-market-dev-keys-proof)'s alternative with minisign and the console.

## `epicstaff-store market dev keys proof`

Usage: `epicstaff-store market dev keys proof --key <key> [--challenge-file <file>] [--challenge <text>] [--json] [--no-input]`

Sign a market's key-proof challenge offline, to paste into the console.

| Argument | Meaning |
|---|---|
| `--key <key>` | Required. Unencrypted minisign secret key to register |
| `--challenge-file <file>` | File holding the market's challenge |
| `--challenge <text>` | The challenge itself, or - to read it from standard input |
| `--json` | Print one [JSON document](#json-output); `data`: `proof`, `origin`, `developer`, `key_id`, `fingerprint`, `public_key`; nothing is printed on standard error |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

**Who:** Nothing is sent: it works on this machine only.

Replaces `market key-proof`. A challenge is one line, `market-key-proof origin=<market origin> developer=<your developer id> nonce=<hex>`. The proof, printed on standard output, is a minisign signature of that line and a line feed, with the line as its trusted comment, so it is good for that market, that account and that challenge only. Standard error names the market, the developer id and the key: check they are yours before you paste, since a proof for another developer id registers your key to their account. Text that is not a challenge is exit `2`.

## `epicstaff-store market dev keys revoke`

Usage: `epicstaff-store market dev keys revoke <ID> [--reason <reason>] [common options]`

Revoke one of your signing keys.

| Argument | Meaning |
|---|---|
| `<ID>` | The key's id |
| `--reason <reason>` | Why, kept with the revocation |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `POST /api/cli/developer/keys/{id}/revoke`.

## `epicstaff-store market dev tokens list`

Usage: `epicstaff-store market dev tokens list [common options] [--page <n> | --all]`

List your tokens (never their secrets).

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `GET /api/cli/developer/tokens`.

## `epicstaff-store market dev tokens create`

Usage: `epicstaff-store market dev tokens create --label <label> [--days <n>] --scope <area:level> [--save-as <profile>] [--plugin <id>] [common options]`

Create a developer API token, confirmed with your password and code; shown once.

| Argument | Meaning |
|---|---|
| `--label <label>` | Required. The token's name, such as the machine it is for |
| `--days <n>` | How long it lasts, 1-365 days (default: the market's) |
| `--scope <area:level>` | Required. What the token may do; repeat for more: plugins:read, plugins:write, builds:read, builds:write, listing:read, listing:write, listing:request. One of `plugins:read`, `plugins:write`, `builds:read`, `builds:write`, `listing:read`, `listing:write`, `listing:request` (repeat for more) |
| `--save-as <profile>` | Keep the token here as this profile instead of printing it |
| `--plugin <id>` | Restrict the token to this plugin id; repeat for more (at most 25; default: every plugin of yours) (repeat for more) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in only, confirmed with your password and, when two-factor sign-in is on, a code, both asked at the terminal. **Calls:** `POST /api/cli/developer/tokens`.

Each `--scope` is `area:level`: `plugins`, `builds` and `listing`, at `read` or `write`, and `listing:request` (the listed switch and deprecations become [pending actions](#pending-actions)). `write` includes `read`. `--plugin` restricts the token to those plugin ids: it sees and acts on them only, and cannot register a new id. The token is printed once, or with `--save-as` kept here as that profile and not printed. No token can manage keys, tokens, the password or two-factor sign-in.

## `epicstaff-store market dev tokens revoke`

Usage: `epicstaff-store market dev tokens revoke <ID> [--reason <reason>] [common options]`

Revoke one of your tokens.

| Argument | Meaning |
|---|---|
| `<ID>` | The token's id |
| `--reason <reason>` | Why, kept with the revocation |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `POST /api/cli/developer/tokens/{id}/revoke`.

## `epicstaff-store market dev listing show`

Usage: `epicstaff-store market dev listing show <PLUGIN> [common options]`

Show the Store page: published, draft, in review.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}/listing`.

## `epicstaff-store market dev listing history`

Usage: `epicstaff-store market dev listing history <PLUGIN> [common options] [--page <n> | --all]`

List the page's revisions.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}/listing/history`.

## `epicstaff-store market dev listing draft`

Usage: `epicstaff-store market dev listing draft <PLUGIN> [--revision <n>] --file <file> [common options]`

Save the page's draft from a JSON file.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `--file <file>` | Required. JSON file holding the draft's content, as `show` prints it under draft |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:write` (or a higher level of that area). **Calls:** `PUT /api/cli/developer/plugins/{id}/listing/draft`.

The file holds the draft's `content` as JSON, as `listing show` prints it. Every listing write sends the listing's `revision`, read first unless `--revision`; a page changed meanwhile is `revision_conflict`, exit `1`.

The draft waits for the plugin's next version: [`versions submit`](#epicstaff-store-market-dev-versions-submit) sends it to review with the version, and the reviewer decides both together. The `Next:` line names that command.

## `epicstaff-store market dev listing discard`

Usage: `epicstaff-store market dev listing discard <PLUGIN> [--revision <n>] [common options]`

Discard the page's draft.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:write` (or a higher level of that area). **Calls:** `DELETE /api/cli/developer/plugins/{id}/listing/draft`.

## `epicstaff-store market dev listing submit`

Usage: `epicstaff-store market dev listing submit <PLUGIN> [--revision <n>] [common options]`

Submit the draft for review on its own; a plugin you registered sends its page with `versions submit` instead.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:write` (or a higher level of that area). **Calls:** `POST /api/cli/developer/plugins/{id}/listing/draft/submit`.

A plugin id you registered has its Store page reviewed with its next version, never on its own: the market answers `page_goes_with_version` (`409`, exit `1`), and the message says what to do instead: keep the draft ([`listing draft`](#epicstaff-store-market-dev-listing-draft)) and submit a version ([`versions submit`](#epicstaff-store-market-dev-versions-submit)), which sends it too. A market older than that still takes the page on its own here.

## `epicstaff-store market dev listing listed`

Usage: `epicstaff-store market dev listing listed <PLUGIN> [--revision <n>] [--on] [--off] [common options] [--wait [--wait-timeout <minutes>]]`

Show the plugin in the Store, or hide it.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `--on` | Show it in the Store |
| `--off` | Hide it from the Store |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** Your CLI session does it at once, with no confirmation. A token with `listing:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `PUT /api/cli/developer/plugins/{id}/listing/listed`.

## `epicstaff-store market dev listing media add`

Usage: `epicstaff-store market dev listing media add <PLUGIN> <FILE> --kind <icon|screenshot> [common options]`

Upload an icon or a screenshot.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<FILE>` | PNG, JPEG, WebP or SVG image |
| `--kind <icon|screenshot>` | Required. What the image is |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:write` (or a higher level of that area). **Calls:** `POST /api/cli/developer/plugins/{id}/media?kind=`.

The image's type comes from its extension: `.png`, `.jpg`/`.jpeg`, `.webp`, `.svg`. The market checks the size and the content.

## `epicstaff-store market dev listing media get`

Usage: `epicstaff-store market dev listing media get <PLUGIN> <SHA256> --out <file> [--force] [common options]`

Save an image of the page.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<SHA256>` | The image's SHA-256, as `show` lists it |
| `--out <file>` | Required. The file to write; never the market's file name |
| `--force` | Replace --out if it exists |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}/media/{sha256}`.

Writes the image to `--out` only; never over an existing file without `--force`, never under the market's file name.

## `epicstaff-store market dev listing media delete`

Usage: `epicstaff-store market dev listing media delete <PLUGIN> <SHA256> [common options]`

Delete an image of the page.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<SHA256>` | The image's SHA-256 |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:write` (or a higher level of that area). **Calls:** `DELETE /api/cli/developer/plugins/{id}/media/{sha256}`.

## `epicstaff-store market dev versions list`

Usage: `epicstaff-store market dev versions list <PLUGIN> [common options]`

List a plugin's versions: those in progress first, then the released ones, newest first.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `plugins:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}`. **Data:** `count` and `results`, the versions.

A **version**, such as `2.1.0`, is what EpicStaff users see in the Store and install; a **build** is one upload of its package, numbered by the market per version. The columns are `VERSION`, `STATE`, `BUILD` (the build it chose, by number, and that build's state), `CHANNEL`, `PUBLISHED`, `STORE PAGE` (the Store page revision that went to review with it, `#3 in_review`) and `NOTE` (a rejection's reason, a revocation's or a deprecation's message). The states are `draft`, `in_review`, `approved` (being published), `released`, `rejected` (a draft again), `revoked` (approved, then revoked before it was published) and `cannot_be_published` (approved, but the key that signed its build was revoked since). The last two are final: such a version is never released and no longer the plugin's unreleased version. A newer market may add states: a state this tool does not know is shown as it comes. A market that keeps no versions answers without them, and its router answers the version routes `404 not_found` or `405`: `versions_unsupported`, exit `1`, for this command and every one below, with or without `--revision`; [`builds submit`](#epicstaff-store-market-dev-builds-submit) still submits there.

## `epicstaff-store market dev versions show`

Usage: `epicstaff-store market dev versions show <PLUGIN> <VERSION> [common options]`

Show a version: its state, build and What's new.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The version's name, such as 2.1.0 |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `plugins:read` (or a higher level of that area). **Calls:** `GET /api/cli/developer/plugins/{id}`. **Data:** the version: `id`, `name`, `state`, `channel`, `whats_new`, `revision`, `build` (`release_id`, `number`, `state`, or null), `created_at`, `submitted_at`, `page` (the Store page revision that went to review with it: `number`, `state`, or null), `approved_at`, `published_at`, `rejection`, `deprecated`, `revoked`, `permissions`, and `can` (`submit`, `rename`, `delete`, `withdraw`, `deprecate`, `undeprecate`: what the market lets you do now).

A version the plugin does not have is `version_not_found`, exit `1`. A `Store page:` note says which Store page change goes, or went, to review with the version. For a draft or rejected version that needs a read of the Store page (`GET /api/cli/developer/plugins/{id}/listing`, `listing:read`); without that scope the note is left out. A market older than pages going with versions sends no `page`, and no note is printed.

## `epicstaff-store market dev versions create`

Usage: `epicstaff-store market dev versions create <PLUGIN> <VERSION> [--build <id>] [--whats-new <text> | --whats-new-file <file>] [common options]`

Create a draft version, newer than every approved or released one; optionally with its build and What's new. A plugin has one unreleased version at a time.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The new version's name: SemVer without +build, such as 2.1.0 |
| `--build <id>` | The release id of a ready build of this version to choose |
| `--whats-new <text>` | What changed in this version, shown to users in the Store (Markdown) |
| `--whats-new-file <file>` | A UTF-8 file holding What's new |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area). **Calls:** `POST /api/cli/developer/plugins/{id}/versions`. **Data:** the version, as [`versions show`](#epicstaff-store-market-dev-versions-show) prints it.

With `--build`, a version that exists already is `version_exists`, and the message adds the command that chooses the build for it instead: ``it exists already: `market dev versions set <plugin> <version> --build <id>` ``.

The build must be the plugin's, `ready`, a build of this version (`2.1.0+linux` is a build of `2.1.0`), and not chosen by another version in progress. What's new is at most 20000 characters (a usage error, exit `2`, before anything is sent); it ships in the Store as the version's changelog, as it was when the version was submitted. The market's refusals (`409`, exit `1`): `version_exists`, `version_not_newer`, `build_not_matching`, `build_not_ready`, `build_in_use`, and `unreleased_version_exists`: the plugin has a version that is not released yet (a draft, in review, approved or rejected), and a plugin has one at a time. Its `details.version` names it, and the message names the commands to see, submit or delete it. A revoked version, or one that cannot be published, does not count.

## `epicstaff-store market dev versions set`

Usage: `epicstaff-store market dev versions set <PLUGIN> <VERSION> [--revision <n>] [--build <id> | --no-build] [--whats-new <text> | --whats-new-file <file>] [common options]`

Change a draft version: choose its build, or edit its What's new.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The version's name, such as 2.1.0 |
| `--revision <n>` | The version's revision you saw (default: read it from the market first); a version changed since is `revision_conflict` |
| `--build <id>` | The release id of a ready build of this version to choose |
| `--no-build` | Clear the build chosen |
| `--whats-new <text>` | What changed in this version, shown to users in the Store (Markdown) |
| `--whats-new-file <file>` | A UTF-8 file holding What's new |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area), and `plugins:read` unless `--revision` is given. **Calls:** `GET /api/cli/developer/plugins/{id}` for the revision unless `--revision` is given, then `PUT /api/cli/developer/plugins/{id}/versions/{version}`. **Data:** the version.

Give at least one change; none is a usage error, exit `2`. A version in review, approved or released is locked: `version_locked` (`409`, exit `1`), and the build refusals of [`versions create`](#epicstaff-store-market-dev-versions-create).

## `epicstaff-store market dev versions rename`

Usage: `epicstaff-store market dev versions rename <PLUGIN> <VERSION> [--revision <n>] <NEW_NAME> [common options]`

Rename a draft version; its build is cleared when it is not a build of the new name.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The version's name, such as 2.1.0 |
| `--revision <n>` | The version's revision you saw (default: read it from the market first); a version changed since is `revision_conflict` |
| `<NEW_NAME>` | The version's new name |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area), and `plugins:read` unless `--revision` is given. **Calls:** `GET /api/cli/developer/plugins/{id}` for the revision unless `--revision` is given, then `POST /api/cli/developer/plugins/{id}/versions/{version}/rename`. **Data:** the version, and `build_cleared` true when its build was cleared, which a `note:` line says too.

## `epicstaff-store market dev versions delete`

Usage: `epicstaff-store market dev versions delete <PLUGIN> <VERSION> [--revision <n>] [common options]`

Delete a draft version; its builds stay.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The version's name, such as 2.1.0 |
| `--revision <n>` | The version's revision you saw (default: read it from the market first); a version changed since is `revision_conflict` |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area), and `plugins:read` unless `--revision` is given. **Calls:** `GET /api/cli/developer/plugins/{id}` for the revision unless `--revision` is given, then `DELETE /api/cli/developer/plugins/{id}/versions/{version}?revision={n}`.

It prints `deleted version <version> of <plugin>; its builds stay` and the `Next:` command that creates a version; with `--json`, `data` is `null`. A version in review, approved or released is `version_locked` (`409`, exit `1`).

## `epicstaff-store market dev versions submit`

Usage: `epicstaff-store market dev versions submit <PLUGIN> <VERSION> [--revision <n>] [common options]`

Submit a draft version, with its chosen build and the Store page's unsent draft, for review.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The version's name, such as 2.1.0 |
| `--revision <n>` | The version's revision you saw (default: read it from the market first); a version changed since is `revision_conflict` |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area), and `plugins:read` unless `--revision` is given. **Calls:** `GET /api/cli/developer/plugins/{id}` for the revision unless `--revision` is given, then `POST /api/cli/developer/plugins/{id}/versions/{version}/submit` with `revision`. **Data:** the version.

A version without a build is `no_build` (`409`, exit `1`); the market refuses a submission for the same reasons as before versions, such as another version of the plugin in review. A person at the market reviews the build with its What's new, and the Store page's unsent draft, if there is one, with them: the version's `page` names it, and a `Store page:` note says whether a page change went. An approved version is published, and its page change with it. A rejected one shows the reviewer's reason and is a draft again, and so is its page change: fix them and submit the version again. [Withdrawing](#epicstaff-store-market-dev-versions-withdraw) puts the page change back to a draft too.

## `epicstaff-store market dev versions withdraw`

Usage: `epicstaff-store market dev versions withdraw <PLUGIN> <VERSION> [--revision <n>] [common options]`

Take a version out of review: it is a draft again.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<VERSION>` | The version's name, such as 2.1.0 |
| `--revision <n>` | The version's revision you saw (default: read it from the market first); a version changed since is `revision_conflict` |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `builds:write` (or a higher level of that area), and `plugins:read` unless `--revision` is given. **Calls:** `GET /api/cli/developer/plugins/{id}` for the revision unless `--revision` is given, then `POST /api/cli/developer/plugins/{id}/versions/{version}/withdraw` with `revision`. **Data:** the version.

A version not in review is `not_in_review` (`409`, exit `1`).

## `epicstaff-store market dev versions deprecate`

Usage: `epicstaff-store market dev versions deprecate <PLUGIN> [--revision <n>] <VERSION> --message <message> [common options] [--wait [--wait-timeout <minutes>]]`

Deprecate a published version, with a message for its users.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `<VERSION>` | The version |
| `--message <message>` | Required. Why, shown in the Store |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** Your CLI session does it at once, with no confirmation. A token with `listing:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `PUT /api/cli/developer/plugins/{id}/versions/{version}/deprecation`.

Unlike the other `versions` commands, its `--revision` is the Store page's revision, as [`listing show`](#epicstaff-store-market-dev-listing-show) prints it: a deprecation changes the Store page.

## `epicstaff-store market dev versions undeprecate`

Usage: `epicstaff-store market dev versions undeprecate <PLUGIN> [--revision <n>] <VERSION> [common options] [--wait [--wait-timeout <minutes>]]`

Withdraw a version's deprecation.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `<VERSION>` | The version |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** Your CLI session does it at once, with no confirmation. A token with `listing:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `DELETE /api/cli/developer/plugins/{id}/versions/{version}/deprecation`.

## `epicstaff-store market admin releases list`

Usage: `epicstaff-store market admin releases list [--state <state>] [common options] [--page <n> | --all]`

List releases, the review queue first.

| Argument | Meaning |
|---|---|
| `--state <state>` | Only this state, such as in_review |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases`.

## `epicstaff-store market admin releases show`

Usage: `epicstaff-store market admin releases show <ID> [common options]`

Show a release: state, checks, review.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}`.

A release in review ends with the command that decides it, its submission number included: `Next: epicstaff-store market admin releases approve <id> --submission <n>` for a person, a `note` event `next: …` with `--json`. Without a number (a release from a repository) the command has no `--submission`; a withdrawn submission has no command.

## `epicstaff-store market admin releases log`

Usage: `epicstaff-store market admin releases log <ID> [--follow] [common options]`

Print a release's build log.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |
| `--follow` | Keep reading until the build log is finished |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/build-log`.

## `epicstaff-store market admin releases findings`

Usage: `epicstaff-store market admin releases findings <ID> [--kind <secrets|static_analysis|vulnerable_dependencies|licences|hidden_code|lockfiles>] [--blocking] [common options] [--page <n> | --all]`

List the findings of a release's checks.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |
| `--kind <secrets|static_analysis|vulnerable_dependencies|licences|hidden_code|lockfiles>` | One check's findings |
| `--blocking` | Only the findings that block the release |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/findings`.

## `epicstaff-store market admin releases permissions`

Usage: `epicstaff-store market admin releases permissions <ID> [common options]`

Show what a release asks for, against the published version.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/permission-diff`.

## `epicstaff-store market admin releases files`

Usage: `epicstaff-store market admin releases files <ID> [common options]`

List the files of a release's package.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/package/files`.

## `epicstaff-store market admin releases file`

Usage: `epicstaff-store market admin releases file <ID> <PATH> [--out <file>] [--force] [common options]`

Print one text file of a release's package, or save it.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |
| `<PATH>` | The file's path in the package |
| `--out <file>` | The file to write; never the market's file name |
| `--force` | Replace --out if it exists |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/package/file?path=`.

As [`market dev builds file`](#epicstaff-store-market-dev-builds-file).

## `epicstaff-store market admin releases diff`

Usage: `epicstaff-store market admin releases diff <ID> [common options]`

Show what changed in a release's package since the baseline.

| Argument | Meaning |
|---|---|
| `<ID>` | The release's release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/package/diff`.

## `epicstaff-store market admin releases download`

Usage: `epicstaff-store market admin releases download <ID> --out <file> [--force] [common options]`

Save a release's unsigned package to a file: never unpacked, never run.

| Argument | Meaning |
|---|---|
| `<ID>` | The release id |
| `--out <file>` | Required. The file to write; never the market's file name |
| `--force` | Replace --out if it exists |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `reviews:read` (or a higher level of that area). **Calls:** `GET /api/cli/releases/{id}/package`.

Writes the unsigned package to `--out` and nowhere else: never under the file name the market sends, never over an existing file without `--force`, through a temporary file renamed at the end. It is never unpacked or run; review it as data. At most 512 MiB.

## `epicstaff-store market admin releases approve`

Usage: `epicstaff-store market admin releases approve <ID> [--submission <n>] [--allow-similar <name>] [common options] [--wait [--wait-timeout <minutes>]]`

Approve a release: it is published.

| Argument | Meaning |
|---|---|
| `<ID>` | The release id |
| `--allow-similar <name>` | A look-alike plugin id the checks flagged that you allow; repeat for more (repeat for more) |
| `--submission <n>` | The number of the uploaded build's submission you read and decide, as [`releases show`](#epicstaff-store-market-admin-releases-show) prints it; required for an upload, none for a release from a repository |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `reviews:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/releases/{id}/approve`.

An uploaded build's decision names the submission you read: `--submission <n>`, the release's `submission.number`, which [`releases show`](#epicstaff-store-market-admin-releases-show) prints in its `Next:` command. It is never read at decision time, which would decide a build submitted since, unseen. Without it the market refuses an upload: `submission_required`, exit `2`, naming `releases show`. One its developer withdrew and submitted again since is `submission_changed` (`409`, exit `1`): read the release again before deciding. A release with no submission (from a repository), or a market older than numbered submissions, takes none. The Store page change that went to review with the build's version is decided with it.

## `epicstaff-store market admin releases reject`

Usage: `epicstaff-store market admin releases reject <ID> [--submission <n>] --reason <reason> [common options] [--wait [--wait-timeout <minutes>]]`

Reject a release; final.

| Argument | Meaning |
|---|---|
| `<ID>` | The release id |
| `--reason <reason>` | Required. Why, shown to the developer |
| `--submission <n>` | The number of the uploaded build's submission you read and decide, as [`releases show`](#epicstaff-store-market-admin-releases-show) prints it; required for an upload, none for a release from a repository |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `reviews:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/releases/{id}/reject`.

The submission is bound as for [`releases approve`](#epicstaff-store-market-admin-releases-approve).

## `epicstaff-store market admin releases retry-checks`

Usage: `epicstaff-store market admin releases retry-checks <ID> [common options]`

Run a release's checks again.

| Argument | Meaning |
|---|---|
| `<ID>` | The release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `POST /api/cli/releases/{id}/checks/retry`.

## `epicstaff-store market admin releases requeue`

Usage: `epicstaff-store market admin releases requeue <ID> [common options]`

Put a release back in the build queue.

| Argument | Meaning |
|---|---|
| `<ID>` | The release id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `POST /api/cli/releases/{id}/requeue`.

## `epicstaff-store market admin releases revoke`

Usage: `epicstaff-store market admin releases revoke <ID> --category <security|malicious|broken|policy|legal|other> --reason <reason> [--replacement <version>] [--confirm-version <version>] [common options] [--wait [--wait-timeout <minutes>]]`

Revoke a published release: EpicStaff refuses to install it.

| Argument | Meaning |
|---|---|
| `<ID>` | The release id |
| `--category <security|malicious|broken|policy|legal|other>` | Required. What kind of problem |
| `--reason <reason>` | Required. Why, shown to every SuperAdmin affected |
| `--replacement <version>` | A version to update to instead |
| `--confirm-version <version>` | The release's version, as a check you name the right one (default: read from the market) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/releases/{id}/revoke`.

The body names the release's version as a check; it is read from the market unless `--confirm-version`.

## `epicstaff-store market admin developers list`

Usage: `epicstaff-store market admin developers list [--status <status>] [--query <text>] [common options] [--page <n> | --all]`

List developers.

| Argument | Meaning |
|---|---|
| `--status <status>` | Only this status, such as active or blocked |
| `--query <text>` | E-mail or name containing this |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `developers:read` (or a higher level of that area). **Calls:** `GET /api/cli/developers`.

## `epicstaff-store market admin developers show`

Usage: `epicstaff-store market admin developers show <ID> [common options]`

Show a developer.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `developers:read` (or a higher level of that area). **Calls:** `GET /api/cli/developers/{id}`.

## `epicstaff-store market admin developers history`

Usage: `epicstaff-store market admin developers history <ID> [common options]`

List a developer's account events.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `developers:read` (or a higher level of that area). **Calls:** `GET /api/cli/developers/{id}/history`.

## `epicstaff-store market admin developers key-uploads`

Usage: `epicstaff-store market admin developers key-uploads <DEVELOPER> <KEY> [common options] [--page <n> | --all]`

List the uploads a developer's key signed.

| Argument | Meaning |
|---|---|
| `<DEVELOPER>` | The developer id |
| `<KEY>` | The key id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `developers:read` (or a higher level of that area). **Calls:** `GET /api/cli/developers/{id}/keys/{key}/uploads`.

## `epicstaff-store market admin developers invite`

Usage: `epicstaff-store market admin developers invite --email <email> --name <name> [common options] [--wait [--wait-timeout <minutes>]]`

Invite a developer: prints their one-time setup link.

| Argument | Meaning |
|---|---|
| `--email <email>` | Required. Their e-mail address |
| `--name <name>` | Required. Their display name |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `developers:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers`.

Prints the one-time setup link the market made, for you to send to the person. A token's prepared request never makes one: the link is made when you approve.

## `epicstaff-store market admin developers rename`

Usage: `epicstaff-store market admin developers rename <ID> --name <name> [common options] [--wait [--wait-timeout <minutes>]]`

Change a developer's display name.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |
| `--name <name>` | Required. Their new display name |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `developers:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `PUT /api/cli/developers/{id}/display-name`.

Prints the developer, as [`developers show`](#epicstaff-store-market-admin-developers-show) does. The name is 1 to 64 characters with no control characters, trimmed by the market: `invalid_display_name` (exit `1`) otherwise; an unknown id is `developer_not_found` (exit `1`).

## `epicstaff-store market admin developers setup-link`

Usage: `epicstaff-store market admin developers setup-link <ID> [common options] [--wait [--wait-timeout <minutes>]]`

Issue a new one-time setup link for a developer who has not set up yet.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `developers:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/setup-link`.

## `epicstaff-store market admin developers reset`

Usage: `epicstaff-store market admin developers reset <ID> [common options] [--wait [--wait-timeout <minutes>]]`

Reset a developer's password and two-factor sign-in: prints a setup link.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `developers:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/reset`.

## `epicstaff-store market admin developers block`

Usage: `epicstaff-store market admin developers block <ID> [--reason <reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Block a developer.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |
| `--reason <reason>` | Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `developers:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/block`.

## `epicstaff-store market admin developers unblock`

Usage: `epicstaff-store market admin developers unblock <ID> [--reason <reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Lift a developer's block.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |
| `--reason <reason>` | Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `developers:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/unblock`.

## `epicstaff-store market admin developers ban`

Usage: `epicstaff-store market admin developers ban <ID> --reason <reason> [--revoke-category <security|malicious|broken|policy|legal|other>] [--revoke-reason <revoke_reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Ban a developer.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |
| `--reason <reason>` | Required. Why |
| `--revoke-category <security|malicious|broken|policy|legal|other>` | Also revoke what is published, in this category (needs --revoke-reason) |
| `--revoke-reason <revoke_reason>` | Why the published versions are revoked |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/ban`.

With `--revoke-category` and `--revoke-reason`, the developer's published releases are revoked too.

## `epicstaff-store market admin developers unban`

Usage: `epicstaff-store market admin developers unban <ID> --reason <reason> [common options] [--wait [--wait-timeout <minutes>]]`

Lift a developer's ban.

| Argument | Meaning |
|---|---|
| `<ID>` | The developer id |
| `--reason <reason>` | Required. Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/unban`.

## `epicstaff-store market admin developers revoke-key`

Usage: `epicstaff-store market admin developers revoke-key <DEVELOPER> <KEY> [--reason <reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Revoke a developer's signing key.

| Argument | Meaning |
|---|---|
| `<DEVELOPER>` | The developer id |
| `<KEY>` | Its id |
| `--reason <reason>` | Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/keys/{key}/revoke`.

## `epicstaff-store market admin developers revoke-token`

Usage: `epicstaff-store market admin developers revoke-token <DEVELOPER> <TOKEN> [--reason <reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Revoke a developer's API token.

| Argument | Meaning |
|---|---|
| `<DEVELOPER>` | The developer id |
| `<TOKEN>` | Its id |
| `--reason <reason>` | Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/tokens/{token}/revoke`.

## `epicstaff-store market admin developers revoke-key-releases`

Usage: `epicstaff-store market admin developers revoke-key-releases <DEVELOPER> <KEY> --category <security|malicious|broken|policy|legal|other> --reason <reason> [common options] [--wait [--wait-timeout <minutes>]]`

Revoke every published release a developer's key signed.

| Argument | Meaning |
|---|---|
| `<DEVELOPER>` | The developer id |
| `<KEY>` | The key id |
| `--category <security|malicious|broken|policy|legal|other>` | Required. What kind of problem |
| `--reason <reason>` | Required. Why, shown to every SuperAdmin affected |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/developers/{id}/keys/{key}/revoke-releases`.

## `epicstaff-store market admin moderation log`

Usage: `epicstaff-store market admin moderation log [--kind <kind>] [common options] [--page <n> | --all]`

List moderation decisions, newest first.

| Argument | Meaning |
|---|---|
| `--kind <kind>` | Only this kind of decision |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `moderation:read` (or a higher level of that area). **Calls:** `GET /api/cli/moderation-log`.

## `epicstaff-store market admin moderation revocations`

Usage: `epicstaff-store market admin moderation revocations [common options] [--page <n> | --all]`

List revoked releases.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `moderation:read` (or a higher level of that area). **Calls:** `GET /api/cli/revocations`.

## `epicstaff-store market admin plugins list`

Usage: `epicstaff-store market admin plugins list [common options] [--page <n> | --all]`

List the registered plugin ids.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `plugins:read` (or a higher level of that area). **Calls:** `GET /api/cli/plugins`.

## `epicstaff-store market admin plugins standing`

Usage: `epicstaff-store market admin plugins standing <PLUGIN> [common options]`

Show a plugin's blocks and revocations.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `moderation:read` (or a higher level of that area). **Calls:** `GET /api/cli/plugins/{id}/standing`.

## `epicstaff-store market admin plugins block`

Usage: `epicstaff-store market admin plugins block <PLUGIN> --reason <reason> [--revoke-category <security|malicious|broken|policy|legal|other>] [--revoke-reason <revoke_reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Block a plugin: no new release is accepted.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--reason <reason>` | Required. Why |
| `--revoke-category <security|malicious|broken|policy|legal|other>` | Also revoke what is published, in this category (needs --revoke-reason) |
| `--revoke-reason <revoke_reason>` | Why the published versions are revoked |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/plugins/{id}/block`.

With `--revoke-category` and `--revoke-reason`, the plugin's published versions are revoked too.

## `epicstaff-store market admin plugins unblock`

Usage: `epicstaff-store market admin plugins unblock <PLUGIN> --reason <reason> [common options] [--wait [--wait-timeout <minutes>]]`

Lift a plugin's block.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--reason <reason>` | Required. Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/plugins/{id}/unblock`.

## `epicstaff-store market admin plugins revoke`

Usage: `epicstaff-store market admin plugins revoke <PLUGIN> --category <security|malicious|broken|policy|legal|other> --reason <reason> [common options] [--wait [--wait-timeout <minutes>]]`

Revoke every published version of a plugin.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--category <security|malicious|broken|policy|legal|other>` | Required. What kind of problem |
| `--reason <reason>` | Required. Why, shown to every SuperAdmin affected |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `moderation:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/plugins/{id}/revoke`.

## `epicstaff-store market admin admins list`

Usage: `epicstaff-store market admin admins list [common options]`

List administrators.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/admins`.

## `epicstaff-store market admin admins history`

Usage: `epicstaff-store market admin admins history <ID> [common options]`

List an administrator's account events.

| Argument | Meaning |
|---|---|
| `<ID>` | The administrator's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/admins/{id}/history`.

## `epicstaff-store market admin admins add`

Usage: `epicstaff-store market admin admins add --email <email> [common options] [--wait [--wait-timeout <minutes>]]`

Add an administrator: prints their one-time setup link.

| Argument | Meaning |
|---|---|
| `--email <email>` | Required. Their e-mail address |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/admins`.

## `epicstaff-store market admin admins remove`

Usage: `epicstaff-store market admin admins remove <ID> [common options] [--wait [--wait-timeout <minutes>]]`

Remove an administrator; their tokens are revoked.

| Argument | Meaning |
|---|---|
| `<ID>` | The administrator's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `DELETE /api/cli/admins/{id}`.

## `epicstaff-store market admin admins restore`

Usage: `epicstaff-store market admin admins restore <ID> [common options] [--wait [--wait-timeout <minutes>]]`

Restore a removed administrator.

| Argument | Meaning |
|---|---|
| `<ID>` | The administrator's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/admins/{id}/restore`.

## `epicstaff-store market admin admins setup-link`

Usage: `epicstaff-store market admin admins setup-link <ID> [common options] [--wait [--wait-timeout <minutes>]]`

Issue a new one-time setup link for an administrator.

| Argument | Meaning |
|---|---|
| `<ID>` | The administrator's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/admins/{id}/setup-link`.

## `epicstaff-store market admin pages queue`

Usage: `epicstaff-store market admin pages queue [common options] [--page <n> | --all]`

List the pages waiting for review.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/page-reviews`.

## `epicstaff-store market admin pages show`

Usage: `epicstaff-store market admin pages show <PLUGIN> [common options]`

Show a plugin's Store page.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/plugins/{id}/listing`.

## `epicstaff-store market admin pages history`

Usage: `epicstaff-store market admin pages history <PLUGIN> [common options] [--page <n> | --all]`

List a page's revisions.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/plugins/{id}/listing/history`.

## `epicstaff-store market admin pages approve`

Usage: `epicstaff-store market admin pages approve <PLUGIN> <N> [--revision <n>] [common options] [--wait [--wait-timeout <minutes>]]`

Approve a page revision: it is published in the Store.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<N>` | The revision number |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `reviews:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/plugins/{id}/listing/revisions/{number}/approve`.

`<N>` is the revision number the queue shows; the body carries the listing's `revision`, read first unless `--revision`. A page revision that went to review with a version is decided with that version's release ([`releases approve`](#epicstaff-store-market-admin-releases-approve) or `reject`), not here: `page_goes_with_version` (`409`, exit `1`). The queue no longer lists such revisions.

## `epicstaff-store market admin pages reject`

Usage: `epicstaff-store market admin pages reject <PLUGIN> <N> [--revision <n>] [--reason <reason>] [common options] [--wait [--wait-timeout <minutes>]]`

Reject a page revision.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<N>` | The revision number |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `--reason <reason>` | Why, shown to the developer |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `reviews:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/plugins/{id}/listing/revisions/{number}/reject`.

A page revision that went to review with a version is rejected with that version's release, as for [`pages approve`](#epicstaff-store-market-admin-pages-approve): `page_goes_with_version`.

## `epicstaff-store market admin pages draft`

Usage: `epicstaff-store market admin pages draft <PLUGIN> [--revision <n>] --file <file> [common options]`

Save the page's draft from a JSON file.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `--file <file>` | Required. JSON file holding the draft's content, as `show` prints it under draft |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `PUT /api/cli/plugins/{id}/listing/draft`.

## `epicstaff-store market admin pages discard`

Usage: `epicstaff-store market admin pages discard <PLUGIN> [--revision <n>] [common options]`

Discard the page's draft.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `DELETE /api/cli/plugins/{id}/listing/draft`.

## `epicstaff-store market admin pages submit`

Usage: `epicstaff-store market admin pages submit <PLUGIN> [--revision <n>] [common options]`

Submit the draft for review.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `POST /api/cli/plugins/{id}/listing/draft/submit`.

## `epicstaff-store market admin pages listed`

Usage: `epicstaff-store market admin pages listed <PLUGIN> [--revision <n>] [--on] [--off] [common options]`

Show the plugin in the Store, or hide it.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `--on` | Show it in the Store |
| `--off` | Hide it from the Store |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `PUT /api/cli/plugins/{id}/listing/listed`.

## `epicstaff-store market admin pages media add`

Usage: `epicstaff-store market admin pages media add <PLUGIN> <FILE> --kind <icon|screenshot> [common options]`

Upload an icon or a screenshot.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<FILE>` | PNG, JPEG, WebP or SVG image |
| `--kind <icon|screenshot>` | Required. What the image is |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `POST /api/cli/plugins/{id}/media?kind=`.

## `epicstaff-store market admin pages media get`

Usage: `epicstaff-store market admin pages media get <PLUGIN> <SHA256> --out <file> [--force] [common options]`

Save an image of the page.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<SHA256>` | The image's SHA-256, as `show` lists it |
| `--out <file>` | Required. The file to write; never the market's file name |
| `--force` | Replace --out if it exists |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `listing:read` (or a higher level of that area). **Calls:** `GET /api/cli/plugins/{id}/media/{sha256}`.

## `epicstaff-store market admin pages media delete`

Usage: `epicstaff-store market admin pages media delete <PLUGIN> <SHA256> [common options]`

Delete an image of the page.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `<SHA256>` | The image's SHA-256 |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `DELETE /api/cli/plugins/{id}/media/{sha256}`.

## `epicstaff-store market admin versions deprecate`

Usage: `epicstaff-store market admin versions deprecate <PLUGIN> [--revision <n>] <VERSION> --message <message> [common options]`

Deprecate a published version, with a message for its users.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `<VERSION>` | The version |
| `--message <message>` | Required. Why, shown in the Store |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `PUT /api/cli/plugins/{id}/versions/{version}/deprecation`.

## `epicstaff-store market admin versions undeprecate`

Usage: `epicstaff-store market admin versions undeprecate <PLUGIN> [--revision <n>] <VERSION> [common options]`

Withdraw a version's deprecation.

| Argument | Meaning |
|---|---|
| `<PLUGIN>` | The plugin id |
| `--revision <n>` | The listing revision you saw (default: read it from the market first) |
| `<VERSION>` | The version |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. For a market-owned plugin. **Calls:** `DELETE /api/cli/plugins/{id}/versions/{version}/deprecation`.

## `epicstaff-store market admin check-exceptions list`

Usage: `epicstaff-store market admin check-exceptions list [common options] [--page <n> | --all]`

List check exceptions.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/check-exceptions`.

## `epicstaff-store market admin check-exceptions add`

Usage: `epicstaff-store market admin check-exceptions add --release <id> --finding <n> --reason <reason> [common options] [--wait [--wait-timeout <minutes>]]`

Allow one finding of a release's checks.

| Argument | Meaning |
|---|---|
| `--release <id>` | Required. The release id |
| `--finding <n>` | Required. The finding's number |
| `--reason <reason>` | Required. Why |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/check-exceptions`.

## `epicstaff-store market admin check-exceptions revoke`

Usage: `epicstaff-store market admin check-exceptions revoke <ID> [common options] [--wait [--wait-timeout <minutes>]]`

Revoke a check exception.

| Argument | Meaning |
|---|---|
| `<ID>` | The exception's id |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `DELETE /api/cli/check-exceptions/{id}`.

## `epicstaff-store market admin review-policy show`

Usage: `epicstaff-store market admin review-policy show [common options]`

Show the review policy.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/review-policy`.

## `epicstaff-store market admin review-policy history`

Usage: `epicstaff-store market admin review-policy history [common options] [--page <n> | --all]`

List the policy's versions.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--page` or `--all` for the pages.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/review-policy/history`.

## `epicstaff-store market admin review-policy set`

Usage: `epicstaff-store market admin review-policy set --file <file> --reason <reason> [--expected-version <n>] [common options] [--wait [--wait-timeout <minutes>]]`

Change the review policy from a JSON file.

| Argument | Meaning |
|---|---|
| `--file <file>` | Required. JSON file: {"rules": {...}, "blocked_licences": [...]}, as `show` prints them |
| `--reason <reason>` | Required. Why, kept with the new version |
| `--expected-version <n>` | The version you changed (default: read it from the market first) |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `PUT /api/cli/review-policy`.

The file holds `{"rules": {...}, "blocked_licences": [...]}` as `review-policy show` prints them. The version you change is read first unless `--expected-version`; a policy changed meanwhile is a conflict, exit `1`.

## `epicstaff-store market admin market show`

Usage: `epicstaff-store market admin market show [common options]`

Show the market's overview.

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/market`.

## `epicstaff-store market admin market access`

Usage: `epicstaff-store market admin market access <mode> [common options] [--wait [--wait-timeout <minutes>]]`

Switch who may read the market.

| Argument | Meaning |
|---|---|
| `<mode>` | Public: anyone; token: a read token One of `public`, `token`. |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `PUT /api/cli/market/access`.

## `epicstaff-store market admin read-tokens list`

Usage: `epicstaff-store market admin read-tokens list [common options]`

List read tokens (labels and tails only).

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** A CLI session, or a token with `governance:read` (or a higher level of that area). **Calls:** `GET /api/cli/market/read-tokens`.

## `epicstaff-store market admin read-tokens create`

Usage: `epicstaff-store market admin read-tokens create --label <label> [common options] [--wait [--wait-timeout <minutes>]]`

Create a read token; shown once.

| Argument | Meaning |
|---|---|
| `--label <label>` | Required. The token's name |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/market/read-tokens`.

Prints the read token once.

## `epicstaff-store market admin read-tokens rename`

Usage: `epicstaff-store market admin read-tokens rename <ID> --label <label> [common options]`

Rename a read token.

| Argument | Meaning |
|---|---|
| `<ID>` | The read token's id |
| `--label <label>` | Required. The new name |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `PATCH /api/cli/market/read-tokens/{id}`.

## `epicstaff-store market admin read-tokens revoke`

Usage: `epicstaff-store market admin read-tokens revoke <ID> [--note <note>] [common options] [--wait [--wait-timeout <minutes>]]`

Revoke a read token.

| Argument | Meaning |
|---|---|
| `<ID>` | The read token's id |
| `--note <note>` | Why, kept with the revocation |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`; `--wait` and `--wait-timeout` for a [pending action](#pending-actions).

**Who:** **Human-only.** A CLI session asks for your password and a two-factor code at the terminal (two-factor sign-in must be on: `two_factor_required_for_cli_decisions` otherwise). A token with `governance:request` makes a [pending action](#pending-actions) for you to approve; any other token exits `6`. **Calls:** `POST /api/cli/market/read-tokens/{id}/revoke`.

## `epicstaff-store market admin tokens list`

Usage: `epicstaff-store market admin tokens list [common options]`

List your admin tokens (never their secrets).

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `GET /api/cli/admin-tokens`.

## `epicstaff-store market admin tokens create`

Usage: `epicstaff-store market admin tokens create --label <label> [--days <n>] --scope <area:level> [--save-as <profile>] [common options]`

Create an admin API token, confirmed with your password and code; shown once.

| Argument | Meaning |
|---|---|
| `--label <label>` | Required. The token's name, such as the machine it is for |
| `--days <n>` | How long it lasts, 1-90 days (default: the market's) |
| `--scope <area:level>` | Required. What the token may do; repeat for more: plugins:read, builds:read, listing:read, reviews:read, reviews:request, moderation:read, moderation:request, developers:read, developers:request, governance:read, governance:request. One of `plugins:read`, `builds:read`, `listing:read`, `reviews:read`, `reviews:request`, `moderation:read`, `moderation:request`, `developers:read`, `developers:request`, `governance:read`, `governance:request` (repeat for more) |
| `--save-as <profile>` | Keep the token here as this profile instead of printing it |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in only, confirmed with your password and, when two-factor sign-in is on, a code, both asked at the terminal. **Calls:** `POST /api/cli/admin-tokens`.

Each `--scope` is `area:level`: `plugins`, `builds` and `listing` at `read`; `reviews`, `moderation`, `developers` and `governance` at `read` or `request` (`request` includes `read`, and turns that area's decisions into [pending actions](#pending-actions) for you to approve). The token lasts 1–90 days (30 by default); an administrator holds at most 5. It is printed once, or with `--save-as` kept as that profile. Removing an administrator revokes their tokens.

## `epicstaff-store market admin tokens revoke`

Usage: `epicstaff-store market admin tokens revoke <ID> [--reason <reason>] [common options]`

Revoke one of your admin tokens.

| Argument | Meaning |
|---|---|
| `<ID>` | The token's id |
| `--reason <reason>` | Why, kept with the revocation |

Also takes [common options](#common-options) `--market`, `--insecure`, `--profile`, `--json`, `--no-input`.

**Who:** Your personal sign-in (a CLI session) only, never a token. **Calls:** `POST /api/cli/admin-tokens/{id}/revoke`.

## `epicstaff-store dev`

Usage: `epicstaff-store dev <source> --runtime-file <file> [--port <port>] [--host <address>] [--no-reload] [--database-url <url>] [--apply-migrations] [--json] [--no-input]`

Runs your plugin's backend from its source, on your machine, for an EpicStaff whose plugin
development mode is on. A SuperAdmin then points the installed plugin at it, and EpicStaff sends
the plugin's backend requests there instead of to the plugin node.
[Local development](../how-to/local-development.md#develop-the-backend-on-your-machine) walks
through it.

```bash
epicstaff-store dev plugin-samples/weather --runtime-file ~/weather-dev/weather-development-runtime.json --port 8001
epicstaff-store dev plugin-samples/weather --runtime-file ~/weather-dev/weather-development-runtime.json --database-url postgresql://weather_app:<password>@127.0.0.1:5433/weather_development --apply-migrations
```

| Argument | Meaning |
|---|---|
| `<source>` | The plugin source directory, with a manifest that has a `backend` section (exit `2` otherwise). A source that breaks the package rules, or whose entrypoint module is not under `backend/src`, is exit `1`, with its problems grouped by file. The source is scanned for secrets as `pack` scans a package: a file that holds an EpicStaff key or a runtime file is exit `2` |
| `--runtime-file <file>` | Required. The development runtime file a SuperAdmin downloaded from the plugin's Development tab. It must lie outside `<source>`, also after following symbolic links (exit `2`: "keep it outside your plugin's source: it holds keys and secret settings"), and be for this plugin: its `plugin.identifier` must be the manifest's `id` (exit `2`). One that cannot be read as a runtime file is exit `1` |
| `--port <port>` | Where the backend listens, 1024–65535. Default `8001` |
| `--host <address>` | The address it listens on: an IP address or `localhost`. Default `127.0.0.1` |
| `--no-reload` | Turn reloading off. By default the backend restarts whenever a file under `<source>/backend/src` changes |
| `--database-url <url>` | A `postgresql://` URL (exit `2` for anything else) of a local database for the backend ([A local database](#a-local-database)). Only for a manifest with a `database` section (exit `2` otherwise). Without it the backend gets no database variables |
| `--apply-migrations` | Apply the plugin's migrations to that database before starting. Needs `--database-url` (exit `2` otherwise) |
| `--json` | Print one [JSON document](#json-output); `data`: `id`, `name`, `version`, `installed_version`, `backend_url`, `plugin_url`, `reload`, `database` (`url` with its password masked, `login_role`, `migrations_applied`, `migrations_already_applied`, `exempt_tables`; `null` without `--database-url`), `warnings`. It is printed once the backend stops, by Ctrl-C or SIGTERM. Standard error carries `backend_starting`, a `warning` per warning and `backend_ready` as [events](#progress-events), with uvicorn's log and your backend's output |
| `--no-input` | Never ask for a value left out: it is then a usage error, exit `2` ([Asking for a value left out](#asking-for-a-value-left-out)) |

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

When they apply, it adds a `!` line under `Installed in EpicStaff` when the source's version is not
the installed one, and at the end, each a `!` line: a note when the source's public paths differ from the installed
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
