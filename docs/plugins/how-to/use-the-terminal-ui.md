# Publish from the terminal UI

The terminal UI is a full-screen, keyboard-driven console for the market. In one place you can
publish a version, follow its market check, edit your Store page, manage signing keys and your
account, and, as an administrator, work the review queue. It runs the same commands as the
[command-line tool](../reference/cli.md), in-process. `L` shows the log of what it ran. Use it
when you work by hand. Scripts, CI and agents use the commands directly
([Drive a market from an agent or CI](drive-a-market-from-an-agent.md)).

## Install it

From an EpicStaff checkout, install the tool with the `tui` extra:

```bash
uv tool install './src/plugin_sdk[tui]'
```

Then go to your plugin's folder, the one holding `manifest.json`, and run `epicstaff-store`
with nothing after it. Started elsewhere, the UI opens on Folder: press `o` to open a plugin
folder, or `n` to make a new plugin from the weather sample.

## Sign in

If you are still signed in to a market, the UI goes from the octopus straight to the main
screen. Otherwise the sign-in fields appear:

1. **Market** holds the last market you used. Press `↓` for the accounts you signed in with
   before, shown as `market · e-mail`. Choosing one fills in the market and the e-mail. For a market on your own machine, `localhost:8090` is enough:
   it is spoken to over `http://`. Any other address uses `https://`.
2. **Email**, then **Password**. Press `enter`.
3. With two-factor sign-in, the Password line becomes **Code**. Type the code from your
   authenticator app and press `enter`.

The password and code are masked, and they are never logged or kept. `esc` continues without
signing in. Press `S` later to sign in.

A market you run behind a private certificate authority fails with `CERTIFICATE_VERIFY_FAILED`.
Start the UI with `epicstaff-store --insecure` (or `EPICSTAFF_STORE_INSECURE=1`) to turn
certificate checks off for that run; the header says `TLS CHECKS OFF` while they are off. Anyone between you and the market can then read and
change the traffic, so use it only against a market you run
([Certificate checks off](../reference/cli.md#certificate-checks-off)).

## Work with several accounts

Each account you sign in with is kept separately, so an administrator account and a developer
account at the same market can both stay signed in. The header shows which one you work as:
market, e-mail, role and profile.

Press `S` for the list of every account kept on this machine and press `enter` on one to switch
to it, with no password. Every pane reloads as that account, and Review appears only for an
administrator. An expired one asks for its password again. While a command runs, `S` waits for
it to finish. With `EPICSTAFF_MARKET_TOKEN` set, the UI works as that token's account and does
not switch. "sign in to another account…" at the
bottom adds one. `O` in **Account** signs out of the current account only.

## Find your way around

The menu on the left lists Folder, Plugins, Keys, Account and, for an administrator, Review.
Press its number to jump there. `tab` moves between the menu and the work pane, `enter` opens
the selected row, and `esc` goes back. `←` and `→` (or `[` and `]`) switch tabs, from the work
pane or from the menu; only a text field keeps them, to move its cursor. A pane wider than the
screen scrolls sideways with `shift+←` and `shift+→`. The bottom line lists the
keys that work where you are, and the last message on its right. `?` shows them all, and `:`
runs any command by name, with `tab` completing it.

Each pane is read from the market in one request and kept for 15 seconds, so moving between
panes and tabs is instant and costs the market nothing. A pane older than that is read again
when you open it; `ctrl+r` reads it at once (a second press within 2 seconds does nothing). A
change you make is sent in one request, and the market answers with the pane as it is after the
change. The spinner on the right of the header turns while a request is in flight. If the market
says you sent too many requests, the header counts down the wait it asks for; nothing is read
from it until then, and `ctrl+r` reads the pane again afterwards.

Every question opens a popup over the panes. In a popup, `enter` accepts, `esc` goes back a step
or cancels, and `tab` completes a path. In a list of choices, `space` ticks one. A yes/no question
takes `y` (or `enter`) for yes and `n` (or `esc`) for no; one that destroys something, such as a
revoke, is red and takes only `y`. Your password and two-factor codes are typed there masked, and
never kept. While a command runs, `esc` hides its popup so you can go on working, and `ctrl+c`
quits. The full key map is in
[The terminal UI](../reference/cli.md#keys).

## Publish a version

1. **Set up a signing key**, once per machine. In **Keys** (`3`), press `n` to create one, then
   `r` to register it with the market as a production key. The market confirms it with your
   password and a code.
2. In **Folder** (`1`), press `v` to validate the source and the built app in `spa/dist`.
   An app built elsewhere: press `a` to choose its folder and its `package-lock.json`. `p` asks
   for a lock it cannot find; leave it empty to pack without one, which only warns (a market
   blocks an app without its lock). A backend whose lock does not pin the SDK yet: `w` chooses
   the SDK wheel. Both are remembered for the folder, and `v` and `p` ask for what they still
   need. A failed validate or pack, or one with warnings, lists them all in the work pane.
3. Press `p` to pack. A popup asks for your secret key, filled with the one you used
   last in this folder; press `enter`. The UI signs the plugin, then verifies the package as EpicStaff would
   install it. For a backend, it downloads the wheels the lock pins. Before your lock pins the
   SDK, it also adds the newest SDK wheel found in `dist/`. If verification fails, the pack has
   failed, and there is nothing to upload.
4. Press `u` to upload. The UI opens the new build in **Plugins** and watches it through the
   market check. The header shows `watching 1 build(s)`, and the row's mark turns from `◐` to `✓`
   when the build is ready, or to `✗` when it is not.
5. Press `[` for **Versions**, then `n` to make the version: pick the ready build, accept the
   name (filled with the build's version, such as `0.2.0`), and type What's new if you like.
   A plugin has one unreleased version at a time, so `n` shows only when every version is
   released, revoked or can no longer be published; otherwise finish, or `x` delete, the one
   there is.
6. With the version selected, press `s`, then `y`, to submit it for review. The question says
   whether your Store page draft goes with it.

A **version**, such as `0.2.0`, is what users see in the Store and install; a **build** is one
upload of its package. The market numbers each version's builds, `0.2.0 (1)`, `0.2.0 (2)`, and a
build that fails its checks costs nothing: upload a fixed one and press `b` on the version to
choose it. On a draft version, `e` edits What's new in your `$EDITOR`, `c` renames it, and `x`
deletes it; `w` withdraws a version from review. A rejected version shows the reviewer's reason
and is a draft again. A version revoked before it was published, or one that can no longer be
published because the key that signed its build was revoked, is final and marked `✗`. The keys
shown are only those the market allows for the selected version. Opening **Versions** says what
needs you now, such as a failed build or a rejected version.

`enter` on a build shows its findings, permissions, diff, files and log; switch between them with
`[` and `]`. You can leave while the market check runs, or quit. The next time you open the UI in
this folder, a build that is still being checked is watched again.

## Edit your Store page

In **Plugins**, open your plugin and press `]` for **Listing**. Press `e` to edit the draft in
your `$EDITOR`; a draft you leave unchanged is not saved. Press `m` to add an image and `x` to
delete the selected one; `d` discards the draft. A saved draft is not sent on its own: it goes to
review with your next version (`s` on **Versions**), and the reviewer decides both together. The
pane says where the draft is: waiting for your next version, or in review with one. On a market
older than that, `s` here submits the draft on its own. On
**Versions** (`]` again), `D` deprecates a released version with a message and `U` undeprecates
it. If someone
changed the page since you opened it, the market refuses the change and sends the page as it is
now, which the pane shows: try again.

The UI does not remove plugins. Remove one in the console, or with
[`epicstaff-store market dev plugins remove`](../reference/cli.md#epicstaff-store-market-dev-plugins-remove)
at a terminal, signed in as yourself: it asks for the plugin id again, your password and a
two-factor code, and a token never may.

## Review releases

In **Review** (`5`, administrators only), `enter` opens a release's details; their first line
names the submission you read. They open on **What
ships**, what an approval publishes: the version and its What's new in full, and the Store page
change that goes with it, field by field (summary, description, categories, tags, homepage,
support, privacy, data disclosure, icon, screenshots). A changed field shows the published value
and the submitted one; the others say unchanged; a first page shows every field. Images are named
by their ids: when the icon or screenshots changed, check them in the console. The other tabs are
the build's findings, permissions, diff, files and log. `a` approves and `r` rejects with a
reason, from the details only, and either names that submission; the approval says what it
covers, such as "Approves build … and its What's new, and Store page #4". If the queue
showed another submission than the release you opened, nothing is decided and the queue is read
again. If the developer withdrew the build and submitted it again since you read it, the market
refuses and sends the queue as it is now: open the release and read it again before you decide. The Store page change that went with the
version is decided with it.

## Your account

**Account** (`4`) has the tabs Profile, Two-factor, Sessions, Pending and Tokens. The keys for
each tab are shown at the bottom. `n` on Tokens makes a CI token in one popup: a label, the
scopes it gets (tick them with `space`), and the days it lasts (empty for the market's default),
then your password and a code. The token is then shown once. Copy it before you press `enter`,
because the UI does not keep it. Revoked and expired tokens are hidden; `R` shows them
(the key bar says how many are hidden), and **Keys** hides revoked keys the same way. Sessions
lists only the sessions that have not ended. `O` signs out.

## What it remembers

For each plugin folder, the UI remembers the market and profile, the key's path, the built
app, its lock and the SDK wheel you chose, the last package and the build you uploaded. It also keeps the markets you signed in to (address and
e-mail), the folders you opened and the key files you used. All of it is kept in
`terminal-ui.json` beside your kept sign-ins. Passwords, codes, tokens and keys are never kept
there.

To forget something, go to **Folder** (`1`) and select the folder. `c` lists the paths
remembered for it (the built app, its lock, the SDK wheel, the signing key, the last package):
pick one and confirm, and it is forgotten. A forgotten signing key is no longer offered in any
folder. `x` forgets the whole folder with everything remembered for it. Forgetting only changes
`terminal-ui.json`: the folder and its files stay where they are, and `o` opens it again.

## When the UI does not open

The UI opens only for a person at a terminal. With `--json`, `--no-input`,
`EPICSTAFF_STORE_OUTPUT=json` or `CI` set, or with any stream redirected, the bare command
prints its usage instead. Without the extra, it also says to install `epicstaff-store[tui]`
([The terminal UI](../reference/cli.md#the-terminal-ui)). The UI also needs a terminal of at
least 80 × 24 cells.
