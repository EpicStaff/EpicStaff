---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# The Run rule: a flow runs the same for every runner

## Context and Problem Statement

A flow has many possible runners: people with Run on it, schedule and webhook triggers (no person), Telegram bots, chat desks, subflow calls. Runs need file credentials and secrets. If the runner's own rights decided what a run may touch, the same flow would succeed for one person and fail for another, and trigger runs would have nobody to ask.

Whose rights decide what a run may do?

## Decision Drivers

- Predictable runs: a flow that works, works for everyone allowed to run it.
- Trigger runs have no person.
- No permission checks in the middle of a run.

## Considered Options

1. **Save-time rule: everything is checked on the saver when saved; a run uses exactly what was saved.**
2. Run-time intersection with the runner's own rights.
3. Credentials scoped to the runner.

## Decision Outcome

Chosen: **option 1** (binding).

- A flow runs **identically for every user with Run on it**. The runner's own file rights never matter.
- Every check of ADR-0006 (references) and ADR-0008 (file access) runs at save time on the saver. Credentials come only from what is saved: the flow's Flow files, its nodes' picks and its agents' surfaces.
- No run-time re-check of saved references. A subflow is checked when it is chosen (View + Run on it); at run time the dispatch runs with the system key, not per runner.

Who may do what with a flow's runs:

| Operation | Needs |
|---|---|
| Start a run (`POST /api/run-session/`) | Run (`use`) on the flow |
| Test-run from a trigger node (`POST /api/run-session/test/`) | Edit and Run on the flow |
| Stop a run | Run on the flow |
| View a run, stream it, read its updates | View on the flow |
| Delete a run session | Delete on the flow |
| Run a node's or a tool's code (`POST /api/run-python-code/`) | Edit on the flow, and Run when a trigger node owns the code; for a tool's code, Edit on the tool |
| Read a Python code result (`/api/python-code-result/{id}/`) | being the user who started that run |

Accepted consequences:

- A runner may see file content in run output that they could not open in Files.
- Grants outlive the configurer's rights.
- View on a flow shows all its runs and their outputs (making runs visible only to their starter is a follow-up).
- A chat desk keeps running its flow after its operator loses View on it (open question).
- A Python code run started by the system API key has no author; its result is readable by nobody.

## Pros and Cons of the Options

### 2. Run-time intersection

- Bad, because the same flow fails for some runners and not others, and trigger runs have no runner to intersect with.

### 3. Runner-scoped credentials

- Bad, because a flow configured to write a report folder would silently write nothing for a runner who cannot see that folder.
