---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# Re-keying a trigger needs Run on every flow that uses it

## Context and Problem Statement

Trigger nodes (webhook, Telegram, schedule) start runs by themselves, so writing one was already gated on flows Run (`use`) at type level. With Run per flow, the gate must name the flow. Some trigger state is shared: a webhook trigger (its auth, path and Online switch) can feed trigger nodes in several flows, and a secret (a webhook key, a Telegram `secret_token`, a Telegram bot key) authenticates those nodes.

The backend review found a critical gap: a person with Edit on a secret could change its value, re-key a trigger used by a flow they cannot run, and start that flow from outside.

What does a change to a trigger, or to the secret it authenticates with, need?

## Decision Drivers

- Whoever can make a flow start must hold Run on it.
- Shared state reaches several flows at once: all or nothing.
- Nothing about hidden flows but that some are affected.

## Considered Options

1. Use on the secret only (as for any secret reference).
2. **Run on every flow whose live trigger nodes the change can bring live or re-key.**
3. Type-level Run.

## Decision Outcome

Chosen: **option 2**, owned by `TriggerNodeAccess` (signatures take the flow, not the organization).

| Change | Needs |
|---|---|
| Create or edit a trigger node in flow G (bulk save with a trigger list, the trigger-node endpoints, Telegram `register-webhook`) | Edit and Run on G; moving a node to another flow needs both there too |
| Delete a trigger node | Edit on G only |
| Update a webhook trigger (auth, path, Online / Offline switch, stop the legacy URL) | Run on **every** flow holding a live trigger node on it, all or nothing |
| Restore a webhook trigger from the recycle bin | the same as updating it |
| Change a secret's value ("Change value", `PUT /api/secrets/{id}/value/`) | Edit on the secret **and** Run on every flow whose live trigger nodes authenticate with it (webhook key, Telegram `secret_token`, Telegram bot key), a binned webhook trigger included |
| Copy a flow that holds trigger nodes; import a new flow; create a flow from a version | Run in the future flow permissions (the new flow has no rule yet) |
| Import replacing a flow | Run on the replaced flow |
| Partial import into a flow | Run on the target flow (its own trigger nodes do not count) |
| Version restore | Run on the version's flow, checked before a bot-key Use refusal |
| Restore a flow from the recycle bin | Run on the binned flow (its rule still applies) |

**Approvers** of Human approval nodes decide how a flow runs, so changing them follows the same rule (`ApproverChangeAccess`): Run on the flow the approvers land in, or Run in the future flow permissions when a copy, an import or a version creates the flow; and View on Memberships, since picking approvers shows the organization's members. Refusals: `403 approvers_need_run_permission`, `403 approvers_need_member_view_permission`. Deleting such a node needs only Edit on the flow.

Refusals:

- Writing a trigger node or changing shared state: `403 trigger_nodes_require_use_permission`, with the refusal body of ADR-0005. Message: "Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or editing them requires the Run permission on their flows." followed by the per-item sentence (`You can't use the flow "Support bot": your role does not have Use on it.`). At most 20 flows are named and the other viewable ones counted; for hidden flows it says only that some are affected (`has_hidden_denied_entities`).
- Copy, import or restore: `403 flow_with_trigger_nodes_requires_use_permission`, "This flow contains trigger nodes (webhook, Telegram, schedule). Copying, importing or restoring it requires the Run permission on flows."
- The frontend shows these under the title "Run permission required".
- `GET /api/webhook-triggers/{id}/flows/` lets the UI warn first: every flow counted, at most 50 listed by name, `id: null` for a flow the caller cannot view.
- A `PUT` echoing `null` for a hidden auth secret keeps the stored secret; only a caller who can view it may clear it.

### Consequences

- Good, because no change to shared trigger state can start a flow the person cannot run.
- Bad, because an admin of secrets cannot rotate a bot key used by a flow they cannot run; someone with Run on every such flow must do it.

## Pros and Cons of the Options

### 1. Use on the secret only

- Bad, because it is the critical gap above.

### 3. Type-level Run

- Bad, because a role with Run on one flow could re-key triggers of every flow.
