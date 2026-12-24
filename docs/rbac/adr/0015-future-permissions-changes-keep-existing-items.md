---
status: accepted
date: 2026-12-11
decision-makers: Artur Drohomeretskyi
---

# A change of the Default Actions keeps the actions of existing items

## Context and Problem Statement

An item's actions are its rule, else the role's Default Actions (ADR-0001). Until now a change of the Default Actions therefore reached every existing item without a rule. Admins who tested the role editor read the Default Actions as "what a new item gets" and were surprised twice:

- Ticking Create on Flows also ticks View (every action needs View), and all 50 existing flows became visible to the role.
- Unticking View in the Default Actions took View from every flow that had no rule of its own.

The top row of a resource type in the role editor did three jobs at once: it showed the state of all items, it edited the Default Actions, and its untick removed an action everywhere. Once the items differed, the Default Actions could not be read at all.

What does a change of the Default Actions do to existing items, and how does an admin change all items at once?

## Decision Drivers

- A change must do what its row says: no existing item changes unless the admin asked for every item.
- A Default Actions change must never open an existing flow or secret.
- The access check on the hot path stays `rule, else Default Actions`; who created an item is still never read (ADR-0002).
- One behaviour for the role editor and for the API.

## Considered Options

1. **Live default (as before):** items without a rule follow every change of the Default Actions.
2. **Live default limited by a setting:** the access check reads "all items / only items this role created", and each item stores which role created it.
3. **Kept actions:** a change of the Default Actions leaves every existing item with the actions it had.

## Decision Outcome

Chosen: **option 3**.

The role editor has three rows per resource type, each with one job:

- **The top row is every item, existing and new.** A tick gives the action to the Default Actions and to every item; an untick removes it from both, items with a rule of their own included. Ticking any action also gives View; removing View removes every action (a folder keeps Create, ADR-0003).
- **The "Default Actions" row is new items.** Changing it changes no existing item.
- **An item row is that item.**

How a save is applied (`RolePermissionEditor`, the only writer):

- Every stored item gets `named change, else ((old actions + given everywhere) - removed everywhere)`, where the old actions are its rule, else the Default Actions before the save. A file or folder without a rule follows the folder above it as the save leaves that folder (ADR-0003); only a top-level one keeps the old Default Actions. A named reset means the Default Actions after the save (a file or folder: what it inherits).
- A rule is stored only where the result differs from the Default Actions after the save (a file or folder: from what it inherits). A rule that stops differing is deleted in the same save. A save that only names single items decides those items alone: an older rule elsewhere that equals the Default Actions stays stored until a Default Actions change or an "everywhere" key decides its kind; such an item is not shown as "Own".
- **"Own"**, in the editor and in every API row (`source: "own"`), means "differs from the Default Actions", compared by value. It no longer means "someone set this by hand".
- The top state of an action is ☑ when the Default Actions hold it and every differing item that can hold it has it, ☐ when neither the Default Actions nor any differing item has it, and "-" otherwise. Only items the caller can view are counted.

The API follows the same rule: `permissions` is the Default Actions. A caller that wants every item changed also sends `give_actions_everywhere` or `remove_actions_everywhere`; both reach every stored item of the kind, hidden ones included.

Removing a Default Action must say what happens to the existing items, so that a removal never looks done while every existing item still holds the action. A save whose `permissions` removes an action from a type with item rules carries `keep_existing_item_actions`: `true` keeps the action on the existing items (they get a rule and show as "Own"), `false` removes it from them too. Without the flag the save is refused with a 400, unless the same save already removes those actions with `remove_actions_everywhere` for every kind of the type. An action no item can hold (Create on a flow) needs no flag: only the Default Actions give it. The role editor shows no control for it: a change on its "Default Actions" row is sent with `true`, a click on the top row with the "everywhere" keys. Adding a Default Action needs no flag and reaches no existing item.

Two things cannot keep their actions, because they cannot hold a rule (ADR-0001): a shared built-in item (a built-in python tool) still follows the Default Actions, and a built-in role has no item rules at all, so it refuses `give_actions_everywhere` as it refuses `remove_actions_everywhere`.

A given set is checked on the request alone: it must hold View next to any other action (on files, Create alone is allowed and reaches folders only). Both "everywhere" keys also reach items in the recycle bin. A folder change may carry `include_inside: true` with or without an action list: the rules inside are reset and everything inside follows the folder, items in the recycle bin that would be restored into it included: a folder that is locked stays locked for what comes back from the bin.

Creating a role follows the same rule: the actions sent as `permissions` are its Default Actions and give nothing on existing items; the create dialog's top row sends `give_actions_everywhere` with them. Duplicating a role copies its Default Actions and rules as they are (ADR-0007).

New items are unchanged (ADR-0002): the "Apply to new …" setting and the rule written at create stay as they are. A folder rule still covers everything inside the folder, existing and new. Changing the Default Actions of Storage Files changes no existing item: a top-level item without a rule gets one holding the actions it had, and what is inside a folder follows that folder.

### Consequences

- Good, because ticking Create no longer shows 50 flows to the role, and unticking a Default Action removes nothing from existing items.
- Good, because a Default Actions change cannot widen access to an existing item, items in the recycle bin included: they are kept like any other item, so a restored flow or secret is exactly as it was, and so is a restored file or folder that returns to the folder it was in. One case is not covered: a file binned on its own whose folder is binned separately afterwards is restored under a folder that is created anew without a rule, and then follows the Default Actions of that moment, as a moved file follows its new folder (ADR-0003). The escalation ceiling therefore finds no gain on existing items for such a change and judges it on future items; for files it also judges it at the saver's own file rules, because a file can later be moved or restored to a place where it follows the Default Actions (ADR-0007).
- Good, because the access check, the creation-time writer and the stored data keep their shape: no migration.
- Bad, because a change of the Default Actions alone stores one rule per existing item of that type (files: per top-level file and folder), and every such item then shows "Own".
- Bad, because a script written for an earlier release that removes an action by sending only `permissions` is now refused until it says what happens to existing items (`keep_existing_item_actions`). A refusal is loud; a removal that silently left the action on every existing item would not be. A script that adds actions the same way reaches new items only. Both are in the release notes.
- Neutral: an admin who ticks only the Default Actions row and expects every item to change sees at once that the items stay as they were and the top cell shows "-".

## Pros and Cons of the Options

### 1. Live default

- Good, because few rules are stored and one tick manages a whole type.
- Bad, because it is the behaviour the admins reported as wrong twice.

### 2. Live default limited by a setting

- Good, because "only what this role creates" becomes a live choice.
- Bad, because the access check gains a branch and every item must store its creator's role, with a backfill for existing items. Flipping the setting removes access from every item at once.
