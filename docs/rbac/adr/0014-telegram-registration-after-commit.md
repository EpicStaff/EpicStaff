---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
consulted: security review, backend code review
---

# Telegram trigger registration runs after the save commits

## Context and Problem Statement

Saving a Telegram trigger node registers its bot's webhook with Telegram. The `post_save` signal called Telegram synchronously, with retries of up to about 34 s, inside the save's transaction. After ADR-0012 that transaction holds the organization's checked-save lock: a slow Telegram call would block every permission-checked save of the organization. A save that later rolled back would also leave Telegram registered for a state the database no longer has.

When does the registration call happen?

## Decision Drivers

- No outside call while the organization's lock is held.
- Telegram must match what the database committed.
- No new infrastructure.

## Considered Options

1. Call Telegram inside the transaction (as before).
2. **Register in `transaction.on_commit`.**
3. An outbox table and a worker that registers later.

## Decision Outcome

Chosen: **option 2**.

- On save and on recycle-bin restore, the node's bot is registered once the transaction commits, if the node is still live then.
- Retiring an old bot's webhook (the node moved to another bot, or was binned or deleted) also runs after commit; the URL to retire is read before.
- If the server stops between the commit and the call, the bot is not registered; it registers on the next save of the node.

### Consequences

- Good, because the organization's lock is never held across a Telegram call.
- Good, because a rolled-back save leaves Telegram as the database describes it.
- Bad, because a crash in the gap leaves the bot unregistered until the next save (release note).

## Pros and Cons of the Options

### 1. Inside the transaction

- Bad, because it stalls every checked save of the organization during Telegram retries.

### 3. Outbox and worker

- Good, because it survives a crash in the gap.
- Bad, because it adds a table, a worker and retries for a rare gap.
