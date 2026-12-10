# Driving `epicstaff-store` from an agent

`epicstaff-store` checks, packs and signs EpicStaff plugins, runs a plugin's backend for
development, and works with plugin markets. Every command speaks the same contract below.
`epicstaff-store describe --json` lists every command, its arguments (read from the parser
itself), exit codes, error codes and events: use it instead of `--help` text.

## Always

- Never run `epicstaff-store` with no command: at a terminal it opens a screen for a person.
  Start with `epicstaff-store describe --json`.
- Run every command with `--json --no-input`, or set `EPICSTAFF_STORE_OUTPUT=json` and pass
  `--no-input`. With either of `--json` or the variable nothing is ever asked at a terminal; a
  value left out is exit `2` at once.
- Read standard output as exactly one JSON document:
  `{"ok": true, "data": ...}` or
  `{"ok": false, "error": {"code", "message", "status", "retry_after", "details"}, "exit_code": n}`.
- Decide on the exit code and `error.code`, never on the wording of a message. Codes are stable:
  never renamed, never given another exit code; new ones may appear.
- Never scrape the text a command prints for a person: its wording, marks and layout change.

## Exit codes

| Exit | Meaning | Do |
|---|---|---|
| `0` | Done | Go on; a `data.pending_action` means a person was asked to approve |
| `1` | Refused: a rule broken, a refusal, a failed build | Read `error.code` and `error.details`; fix the input or stop |
| `2` | Called wrongly | Fix the command line; `error.details.usage` is the usage line |
| `3` | Stopped before the outcome was known (`--wait` ran out, Ctrl-C) | Check again later |
| `4` | Market: sign in needed | Stop: a new token, or a person runs `market login` |
| `5` | Market: not permitted | Stop: `scope_missing` names the scope the credential lacks |
| `6` | A person must do this | Hand `error.details.command` to the person; do not retry |
| `7` | Market: try later | Wait `error.retry_after` seconds, then retry |

## Progress events

With `--json`, a long command writes one JSON object per line to standard error while it works:
`{"event": "<name>", ...}`. `pack` reports `phase_started` and `phase_finished` (`download_wheels`
per platform with the wheel count), `market dev upload` reports `upload_started`,
`upload_progress`, `uploaded`, and with `--wait` `build_state`, then `build_verdict` or
`wait_stopped`; `--wait` on a pending action reports `pending_action_status`; `dev` reports
`backend_starting`, a `warning` per warning, and `backend_ready` once its port accepts
connections. A `note` event is a line a person would have read. Ignore standard error lines that
are not such objects: they come from `pip`, uvicorn or the plugin's backend. The final result is
only ever the document on standard output.

## Credentials

- Give a market credential with `EPICSTAFF_MARKET_TOKEN` (a scoped developer or admin token) and
  the market with `EPICSTAFF_MARKET_URL` or `--market`. Never read or copy the credentials file.
- `market whoami --json` lists the credential's `capabilities`: what it may call.
- The market limits how often one address calls it. To see a whole account, your keys, your
  plugins or one plugin, read `market view NAME [ID] --json`: one request instead of several
  lists. After exit `7`, wait `error.retry_after` seconds once; never retry in a loop.
- Never add `--insecure` or `EPICSTAFF_STORE_INSECURE` yourself: it turns TLS certificate checks
  off, for a market a person runs behind a private CA. When a person set it, a `note` event
  says so once per run; `CERTIFICATE_VERIFY_FAILED` is theirs to decide, not a retry.
- A token with an area's `request` scope turns a human-only action into a pending action for its
  owner (exit `0`, `data.pending_action`); `--wait` follows it.

## What needs a person

Passwords, two-factor codes, setup links, creating tokens, registering signing keys and every
administrator decision are a person's. They are read only from a terminal, never from standard
input, options or the environment. Without one the command exits `6` with
`error.code` `human_confirmation_required` (or the market's `human_decision_required`) and
`error.details.command`, the command a person runs. Never ask a person to paste a password or a
code into a chat, and never put one in a file or a variable.

## Before the market

A typical developer flow, each step with `--json --no-input`:

1. `epicstaff-store validate <source> --spa-dir <built app>`
2. `epicstaff-store pack <source> --spa-dir <built app> --key <secret key> --out <file>.esplugin`
3. `epicstaff-store market dev upload <file>.esplugin --wait`
4. When `data.state` is `ready`: `epicstaff-store market dev versions create <plugin> <version>
   --build <release id>` (the version is `data.version` without its `+build` part; for a draft
   version that exists already, `market dev versions set <plugin> <version> --build <release id>`)
5. `epicstaff-store market dev versions submit <plugin> <version>`

Steps 4 and 5 need a token with `builds:write` and `plugins:read` (`plugins:read` reads the
version's revision; give `--revision` to skip that read).

A version (`2.1.0`) is what the Store shows; a build is one upload of it. A plugin has one
unreleased version at a time: `unreleased_version_exists` names it in `error.details.version`;
submit or delete that one first. The Store page draft (`market dev listing draft`) goes to review
with the next `versions submit`; `listing submit` answers `page_goes_with_version`. `market dev
builds submit` is deprecated. A market older than versions answers `versions_unsupported`: submit
the build with `market dev builds submit <release id>` there. Removing a plugin
(`market dev plugins remove`) is a person's, with a two-factor code: a token never may (exit `5`,
`personal_sign_in_required`), and with `--json` a session exits `6`.

A reviewer's `market admin releases approve` or `reject` of an uploaded build names the
submission read: `--submission <n>`, the `submission.number` of `market admin releases show
<id>` (its `note` event `next: …` is the whole command). It is never read at decision time.
Without it the market refuses an upload with `submission_required` (exit `2`, `error.details.command`
is the `releases show` to read); `submission_changed` (exit `1`) means the developer submitted
again since: read the release again. A release from a repository has no submission and takes none.
