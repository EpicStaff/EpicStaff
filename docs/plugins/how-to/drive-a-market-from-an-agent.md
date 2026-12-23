# Drive a market from an agent or CI

Everything a market service's console does, `epicstaff-store market account|dev|admin ...`
does too ([reference](../reference/cli.md#market-service-commands)), so a CI job or an agent such
as Claude Code can upload builds, read review queues and prepare decisions. What stays a person's:
publishing, withdrawing and restricting (every administrator decision, a plugin's listed switch,
deprecations), and everything about credentials and the account. This guide sets an agent up so
it can do the first kind and hands the second to you.

## Pick a credential

| The agent runs | Give it | Why |
|---|---|---|
| In CI, unattended | A scoped API token, in `EPICSTAFF_MARKET_TOKEN` | Lives up to a year (developer) or 90 days (admin), reaches only its scopes, revocable at once, never written to disk |
| Beside you, in your shell | A scoped API token kept as its own profile | It cannot use your account's power by accident; human-only actions become pending actions you approve |
| Beside you, with your CLI session | Nothing more: it uses your profile | Reaches everything your account may do but decisions and credentials, for 12 hours. Convenient, and the widest: prefer a token |

A CLI session on disk is a bearer for its lifetime: anything running as you can use it for any
action that needs no confirmation. Keep sessions short-lived (`market logout` when done) and
check `market account sessions list` now and then.

## Create a scoped token

Scopes are `area:level`
([table](../reference/cli.md#credentials-and-profiles)): `read` looks, `write` acts, `request`
prepares a human-only action for you to approve. Give the fewest.

A developer's CI that uploads builds of one plugin and submits its versions:

```bash
epicstaff-store market dev tokens create --label ci-weather --days 90 --scope builds:write --scope plugins:read --plugin weather
```

An agent that drafts Store pages and may ask to list or deprecate, kept on this machine as the
profile `agent`, so the secret is never printed:

```bash
epicstaff-store market dev tokens create --label claude --days 7 --scope listing:request --scope listing:write --save-as agent
```

An administrator's review assistant that reads everything a review needs and may ask for
approvals and rejections:

```bash
epicstaff-store market admin tokens create --label review-assistant --days 30 --scope reviews:request --scope developers:read --scope governance:read --save-as reviewer
```

Creating a token asks for your password and code at the terminal; no token can create another.
`--plugin` (developer tokens) restricts a token to up to 25 plugin ids: it sees only those, and
cannot register a new id.

## What the agent reads

Every command takes `--json` and prints exactly one document:
`{"ok": true, "data": ...}` with the market's answer unchanged, or
`{"ok": false, "error": {"code", "message", "status", "retry_after", "details"}, "exit_code": n}`.
Set `EPICSTAFF_STORE_OUTPUT=json` in the agent's environment to get it from every command,
`validate`, `pack` and the other local commands included, without adding `--json` to each
([JSON output](../reference/cli.md#json-output)). `market whoami --json` lists the credential's
`capabilities`, which is what the agent may call.

Let the agent learn the tool from the tool itself, so what it knows matches the version it runs:

```bash
epicstaff-store describe --guide
epicstaff-store describe --json
```

`describe --guide` prints the guide for agents shipped with the tool: always `--json --no-input`,
what each exit code asks of it, and what only a person may do. Put it in the agent's
instructions, or have the agent run it first. `describe --json` lists every command with its
arguments (required or not, kind, choices, default), whether it uses the network or may need a
person, the fields of its `data`, and every exit code, error code and event
([`describe`](../reference/cli.md#epicstaff-store-describe)).

While a long command works, standard error carries its progress as one JSON object per line,
such as `{"event":"build_state","release_id":"...","state":"checking","failure_code":null}`:
the upload, each state of the build under `--wait`, the verdict, a pending action's status
([Progress events](../reference/cli.md#progress-events)). Standard output stays the one result
document; skip standard error lines that are not such objects.

| Exit | The agent should |
|---|---|
| `0` | Go on. A `pending_action` in `data` means you were asked to approve: tell you, or `--wait` |
| `1` | Read `error.code`; fix the input or stop |
| `2` | Fix the command line |
| `3` | The wait ended before a decision: check again later |
| `4` | Stop: it needs a new token, or you need to `market login` again |
| `5` | Stop: the credential may not do this (`scope_missing` names the scope) |
| `6` | Hand `error.details.command` to you: a person runs it at a terminal |
| `7` | Retry after `error.retry_after` seconds, or later |

The market limits how often one address calls it. To read a whole screen (the account, the
keys, the plugins, one plugin, the review queue), use
[`market view`](../reference/cli.md#epicstaff-store-market-view): one request instead of
several lists.

Pass `--no-input` too. At a terminal the tool asks for a required value left out; with
`--no-input`, `--json`, `EPICSTAFF_STORE_OUTPUT=json`, a non-empty `CI` or a standard input that
is not a terminal it never asks and nothing waits: a value left out is exit `2` at once, and a
password or code only a person gives is exit `6`
([Asking for a value left out](../reference/cli.md#asking-for-a-value-left-out)).

## Hand decisions to a person

With a token that holds the area's `request` scope, a human-only command answers with a pending
action, exit `0`:

```bash
epicstaff-store market admin releases approve 0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f --profile reviewer --json --no-input
```

You see it in the console's **Pending actions** page, or:

```bash
epicstaff-store market account pending list
epicstaff-store market account pending show <id>
epicstaff-store market account pending approve <id>
```

Approving asks for your password and a current two-factor code at the terminal, then runs the
request as you; `reject` runs nothing. A pending action expires after 24 hours. The agent can
follow it with `--wait` (exit `0` approved and done, `1` rejected or failed, `3` still pending),
read it with `market account pending show <id>`, and cancel its own.

With a token without `request`, or a CLI session and no terminal, the command exits `6` and
`error.details.command` is the command to run yourself.

## Never pipe a password

Passwords and codes are read only from the terminal (`/dev/tty`), never from options,
environment variables or standard input, so they cannot be scripted, and an agent cannot type
them. Do not work around it: a password in a prompt, a file or the environment is within an
agent's reach, and the second factor is what shows the market a person decided. If a tool asks
you to paste a password or a code into a chat, refuse.

## Narrow Claude Code's permissions

For a session that drives a market, allow the market commands, keep the agent away from your
sign-in and the credentials file, and let it change files only in its working folder. In the
project's `.claude/settings.json`:

```json
{
  "permissions": {
    "allow": [
      "Bash(epicstaff-store market *)",
      "Edit(./review/**)"
    ],
    "deny": [
      "Bash(epicstaff-store market login*)",
      "Bash(epicstaff-store market account *)",
      "Bash(epicstaff-store market dev tokens create*)",
      "Bash(epicstaff-store market admin tokens create*)",
      "Read(~/.config/epicstaff-store/**)",
      "Edit(~/.config/**)"
    ]
  }
}
```

A `deny` rule wins over every `allow`, so do not deny `Edit` or `Write` broadly: that would block
the working folder too. Edits anywhere outside `./review/` still ask you; do not run such a
session in a mode that accepts edits or bypasses permissions. Give the agent a token profile
(`--profile reviewer`) or `EPICSTAFF_MARKET_TOKEN`, never the credentials file.

For a review session, keep the agent read-only: a review needs `releases show`, `findings`,
`permissions`, `files`, `file` and `diff`, which read the package as data. `releases download`
writes only where `--out` says and never unpacks; do not let the agent unpack or run what it
downloads.

## When something leaks

- A token: `market dev tokens revoke <id>` or `market admin tokens revoke <id>`; it stops at once.
  Pending actions it asked for can be rejected or cancelled.
- A CLI session: `market account sessions end --all`.
- Every state-changing request is recorded by the market with the credential that made it, and
  every decision says whether it came from the console or the CLI.
