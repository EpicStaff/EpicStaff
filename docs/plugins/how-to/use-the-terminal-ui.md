# Publish from the terminal UI

The terminal UI takes you through the market tasks one step at a time: signing in, a signing
key, publishing a version, your plugins and Store page, your account and, for an administrator,
the review queue. It runs the same commands as the [command-line tool](../reference/cli.md)
and shows each one before it runs. Use it when you work by hand. Scripts, CI and agents use the
commands directly ([Drive a market from an agent or CI](drive-a-market-from-an-agent.md)).

## Install it

From an EpicStaff checkout, install the tool with the `tui` extra:

```bash
uv tool install './src/plugin_sdk[tui]'
```

Then go to your plugin's folder, the one holding `manifest.json`, and run `epicstaff-plugin`
with nothing after it. Started elsewhere, the UI asks for the folder when a task needs one.

## Publish a version

1. **Sign in.** Choose a kept profile, or sign in to a market with your email. Your password and
   two-factor code are typed into masked dialogs and never kept.
2. **Set up a signing key**, once per machine. Pick your secret key file or create one, then
   register it as a production key. The market confirms it with your password and a code.
3. **Publish a version.**
   - **Validate** checks the source and the built app in `spa/dist`.
   - **Pack** packs and signs the plugin, then verifies the package as EpicStaff would install
     it. For a backend, it downloads the wheels the lock pins. Before your lock pins the SDK, it
     also adds the newest SDK wheel found in `dist/`.
   - **Upload** sends the package. The upload becomes a build.
   - **Market check** follows the build until it is ready, failed or rejected. Read its
     findings, permissions and log from the same step.
   - **Submit for review** when the build is ready.

The Market check can take a while. Press **Stop watching**, or quit: the next time you open
Publish in this folder, while that build is still being checked, it starts again at its Market
check.

## What it remembers

For each plugin folder, the UI remembers the market and profile, the key's path, the app's
build folder, the SDK wheel, the last package and the build you uploaded. They are kept in
`terminal-ui.json` beside your kept sign-ins. Passwords, codes, tokens and keys are never kept
there.

## When the UI does not open

The UI opens only for a person at a terminal. With `--json`, `--no-input`,
`EPICSTAFF_PLUGIN_OUTPUT=json` or `CI` set, or with any stream redirected, the bare command
prints its usage instead. Without the extra, it also says to install `epicstaff-plugin[tui]`
([The terminal UI](../reference/cli.md#the-terminal-ui)).
