# Per-item permissions

This page is for organization admins and anyone who manages roles. It explains how a custom role can hold its own rule for one flow, agent, tool, knowledge source, secret, file or folder.

For the API, see [roles_and_permissions.md](roles_and_permissions.md). For the design decisions, see [adr/README.md](adr/README.md).

## Contents

0. [Words used on this page](#words-used-on-this-page)
1. [What an item rule is](#1-what-an-item-rule-is)
2. [Default Actions or item rule: which wins](#2-default-actions-or-item-rule-which-wins)
3. [The actions, kind by kind](#3-the-actions-kind-by-kind)
4. [Files and folders](#4-files-and-folders)
5. [New items](#5-new-items)
6. [What you see for an item you cannot View](#6-what-you-see-for-an-item-you-cannot-view)
7. [Refusal messages](#7-refusal-messages)
8. [Attaching an agent, a tool or a file](#8-attaching-an-agent-a-tool-or-a-file)
9. [Machine file access](#9-machine-file-access)
10. [Who can run a flow](#10-who-can-run-a-flow)
11. [Changing a secret or a trigger key](#11-changing-a-secret-or-a-trigger-key)
12. [Copy, import, restore, recycle bin and versions](#12-copy-import-restore-recycle-bin-and-versions)
13. [Editing a role](#13-editing-a-role)
14. [Limits](#14-limits)
15. [What changed after the upgrade](#15-what-changed-after-the-upgrade)

---

## Words used on this page

| Word | What it means | Example |
|---|---|---|
| **Item** | One flow, agent, tool, knowledge source, secret, file or folder. | the flow Refund bot |
| **Resource type** | All items of one kind, as one row in the role editor. | Flows |
| **Default Actions** | What a role gets on a **new** item of a resource type. Existing items that are not marked Own show the same actions. Changing the Default Actions changes new items only. | the role Support: Flows — View |
| **Item rule** (shown as **Own**) | What a role may do with **one** item, when that differs from the Default Actions. | the role Support: the flow Refund bot — View, Edit |
| **Hidden item** | An item your role cannot View. For you it does not exist. | the role Support cannot View the flow Payroll |
| **Run** | Start and stop a flow. **In the role editor, Run is the column "Use" on the Flows row.** | the role Support may run Refund bot: tick Use on Refund bot |
| **Use** (secrets) | Start using a secret in a flow, tool or setting. | put the secret Telegram bot key into a Telegram trigger |
| **Reference** | One item uses another. | the flow Refund bot uses the agent Accountant |
| **Trigger node** | A node that starts its flow by itself: on a webhook call, a Telegram message or a schedule. | the Telegram trigger of Refund bot |
| **Machine** | Something that works on files while a flow runs, with no person at the keyboard: an agent, a code node, a File Extractor node or an Audio node. | the agent Accountant reads invoices |
| **File access list** | The list of files and folders a machine may touch, and how (List, View, Edit, Delete). | the Python node "Export CSV" may Edit `/reports/` |
| **Surface** | An agent's settings page for what it may use: tools, knowledge sources and its file access list. | the surface of Accountant allows View on `/finance/` |
| **Node's own surface** | The extra surface of one agent or task node in one flow. Its rows apply only to that node, for example a deny that narrows the agent in this flow. | in Refund bot, the Accountant node denies `/finance/payroll/` |
| **"You cannot give more than you have"** | You can only give a role, or a machine, actions you hold yourself on that item. | you can let Accountant read `/finance/` only if you can View `/finance/` and everything inside it |
| **Drop box** | A folder where a role may upload but not look. | the role Applicants may upload into `/cv/` but sees nothing there |

## 1. What an item rule is

A role has one row of actions per resource type, for example "Flows: View, Edit". These are the role's **Default Actions**. A new item of that type gets them, and every existing item that is not marked Own has the same actions.

An **item rule** is a set of actions for **one** item that differs from the Default Actions. The role editor marks such an item **Own**.

Use an item rule when one item must differ from the rest:

- The role Support may edit the flow Refund bot, but must not see the flow Payroll.
- The role Analysts may view every file, but may edit only the folder `/finance/drafts/`.
- The role Support may use the secret Telegram bot key, but no other secret.

Who can have item rules:

- **Custom roles only.** Built-in roles (Viewer, Member, Org Admin …) never get item rules. If one person needs special access, give them a custom role. "Duplicate role" makes a copy to start from.
- There are no rules for single users.
- A superadmin can do everything, as before.

Item rules exist for six kinds of items: flows, agents, tools (Python and MCP), knowledge sources, secrets, and files and folders. Every other resource type works as before.

## 2. Default Actions or item rule: which wins

**The item rule wins, completely.** It replaces the Default Actions for that item. It is never added to them.

| Role Support | Flow Refund bot | Flow Payroll | Any other flow |
|---|---|---|---|
| Default Actions for flows: View | rule: View, Edit | rule: no actions | — |
| Result | View, Edit | hidden | View |

- A rule may give **more** than the Default Actions (Edit on Refund bot) or **less** (nothing on Payroll).
- A rule with **no actions** hides the item from the role.
- An item is **Own** only while its actions differ from the Default Actions. Tick it back to the same actions and the Own mark goes away; no rule is kept. **Reset to default** does the same in one click.
- **Changing the Default Actions never changes an existing item.** It changes what new items get. Example: Support has Default Actions View and 50 flows. You untick View in the Default Actions row: the 50 flows keep View and are now marked Own, and a new flow gets nothing. Tick View again and the marks go away.
- To change **every** item at once, use the top row of the resource type ([section 13](#13-editing-a-role)).
- An item in the recycle bin is kept too: restored later to where it was, it has the actions it had. The one exception is a built-in tool that every organization shares: it cannot have actions of its own and always follows the Default Actions.
- **Every action needs View.** Ticking any action also ticks View. Unticking View clears the row. The one exception is a folder with only Create (a drop box, see [section 4](#4-files-and-folders)).

## 3. The actions, kind by kind

**On flows, the column "Use" in the role editor means Run.** This page calls it Run; the role editor and some messages say Use.

| Kind | View | Edit | Delete | Export | Use / Run |
|---|---|---|---|---|---|
| Flow | open it, see its runs, versions and assistant chat | change nodes, save, restore or delete versions | delete the flow and its runs | export it | **Run**: start and stop runs, add or change trigger nodes |
| Agent | open it, chat with it | change it, its realtime part and the surfaces it owns (surfaces also need the Surfaces permission) | delete it | export it | — |
| Tool (Python or MCP) | open it | change it and its configurations | delete it | export it | — |
| Knowledge source | open, preview, search | add, change or remove documents; create or re-index a RAG | delete it, with its documents | export or download documents | — |
| Secret | see its name in lists and pickers (never the value) | change its value ("Change value"; the name never changes) | delete it | — | **Use**: start using it in a flow, tool or config |
| File or folder | open, preview, search | rename, move, replace by upload | delete | download | — |

- **Create** stays a Default Action for the whole type: an item rule cannot give it. Files are the exception: Create is set per folder.
- Content of an item follows the item: nodes, runs and versions follow their flow; documents follow their knowledge source; configurations follow their tool. Reading content needs View on the item; changing it needs Edit on the item. Deleting a flow's runs needs Delete on the flow.
- Built-in tools are shared by every organization. They cannot have item rules, and nobody can delete them.

## 4. Files and folders

A rule on a folder also applies to **everything inside it**, at any depth. The nearest rule wins.

Example for the role Analysts, Default Actions for files: View.

| Item | Rule | Result |
|---|---|---|
| `/finance/` | View | View |
| `/finance/report.pdf` | — | View (from `/finance/`) |
| `/finance/drafts/` | View, Edit, Create | View, Edit, Create |
| `/finance/drafts/q1.xlsx` | — | View, Edit (from `/finance/drafts/`) |
| `/hr/` | no actions | hidden, with everything inside |

- A folder inside may have **more** than its parent, or less.
- A rule stays with its file or folder when you rename or move it. A copy gets no rule: it takes the rule of the folder it lands in.
- A **new file** (uploaded by a person or written by an agent) takes the rule of the folder it lands in.

**Folders on the way.** If you can see `/hr/2026/payslips.pdf` but not `/hr/`, the folder `/hr/` still shows, by name only, so you can reach the file. It shows only the way to what you can see. You cannot act on it.

**Drop box.** A folder rule with Create and no View is **upload only**. The role can upload files and make folders there, but sees nothing inside, not even its own uploads. If an upload has the same name as a file the uploader cannot see, it is saved under a new name ending in "#N". Nothing is replaced.

What each file operation needs:

| Operation | Needs |
|---|---|
| Open, preview, search | View |
| Download a file | Export |
| Download a folder as ZIP | Export. Files you can see but not export are left out, and the download says how many. Files you cannot see are left out silently. |
| Upload, new folder | Create on the folder. Replacing a file also needs Edit on it. |
| Rename | Edit |
| Move | Edit on the item, and Create on the destination folder. A folder moves only if you have Edit on everything inside it. |
| Copy | View on what you copy, and Create on the destination folder. A folder is copied with only what you can see. |
| Delete a folder | Delete on everything inside it. If one item cannot be deleted, nothing is deleted. |

## 5. New items

For flows, agents, tools, knowledge sources and secrets, each custom role has a switch **"Apply to new {flows | agents | tools | knowledge sources | secrets}"** on the Default Actions row of the type. It is on by default. Its hover says: "On: every new flow gets the Default Actions. Off: only flows that members of this role create get them."

- **On**: a new item gets the role's Default Actions.
- **Off**: a new item created by someone from **another** role is hidden from this role. The role editor lists it with no actions. An admin can give the role access later.
- An item created by a **member of the role** always gets the role's Default Actions, whatever the setting says.

Example: the role Support has "Apply to new flows" off and Default Actions View, Create.

- An admin creates the flow Payroll. Support does not see it.
- A Support member creates the flow Refund bot. Every Support member sees it.

Turning the switch on later does not open items that were created while it was off. A later change of the Default Actions does not reach existing items either ([section 2](#2-default-actions-or-item-rule-which-wins)).

Built-in roles always behave as if the setting is on. Files and folders have no setting: they follow their folder.

## 6. What you see for an item you cannot View

An item you cannot View behaves as if it does not exist:

- It is not in any list or search.
- Opening it gives "not found", the same as for an item that never existed.

You still see the **name** of an item you cannot View when something you can see uses it. For example, you can open the flow Refund bot, which uses the agent Accountant that you cannot see:

- The agent node shows "Accountant" with a lock. You cannot open the agent or see its settings.
- Delete warnings, the recycle bin and export reports name such items too.
- The version history shows "(No access)" for an item you cannot see, and "(Deleted)" for one that is gone.

You cannot replace or remove a secret you cannot see from a form; it stays as it is when you save.

Names of flows, agents and tools are unique in an organization. If you create a flow called "Payroll" and a hidden flow already has that name, you get "already exists".

## 7. Refusal messages

If you can see an item but lack the action, the request is refused with a message that names the item and the action:

- `You can't edit the flow "Refund bot": your role does not have Edit on it.`
- `You can't delete 3 flows: "Refund bot", "Billing bot", "Intake".`

Messages about Run on flows say **Use**, because that is the column name: `You can't use the flow "Refund bot": your role does not have Use on it.` It means you lack Run on that flow.

A refusal names **at most 20** items you can see, whether you named the items (a bulk delete) or the action reached them (everything inside a folder, every flow that uses a trigger). The rest are counted at the end:

- "… and 3 more." — 3 more items you can see.
- "It also affects 2 items you can't see." — 2 items you cannot see. They are only counted, never named. If nothing could be named, the sentence is "You can't do this: it affects 2 items you can't see."

Example: 25 flows use a webhook trigger. You can see 23 of them and you have Run on none. Changing the trigger is refused with:

> Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or editing them requires the Run permission on their flows. You can't use 20 flows: "Billing bot", "Intake", *(18 more names)*. … and 3 more. It also affects 2 items you can't see.

Some refusals have a message of their own, for example `Can't edit 'CSV parser': it runs with file access you don't have`. The app then adds the items after "Not allowed:", ending with " … and N more" and ", and N you can't see" (or " … and N you can't see" when there is no "more" part).

The request is all or nothing: if one item is refused, nothing is done. **What to do:** ask an admin to give your role the missing action on the named items, or leave those items out of the request.

**Save in progress.** Some saves check permissions on files and secrets (node saves, imports, copies, restores). In one organization these run one at a time. If another such save takes longer than 10 seconds, you see:

> Another save in this organization is in progress. Try again in a moment.

Nothing was saved. Try again. The flow editor keeps your changes.

## 8. Attaching an agent, a tool or a file

When you **add** a reference, you need an action on the item you attach:

| You attach | You need on it |
|---|---|
| an agent, a tool, a knowledge source or a file | View |
| a secret | Use |
| a flow as a subflow | View and Run |

- References that are already there keep working when you save, even if you lost access to the item.
- Access is checked when you save, not when the flow runs. A flow keeps using an agent even after its author lost View on it.
- If the item is hidden from you, the save says it was not found.

Example: the role Support has View on the agent Accountant. A Support member can add Accountant to the flow Refund bot. A role without View on Accountant cannot.

**What to do:** to let a role build flows with an agent, tool, knowledge source or file, give the role View on that item (or Use, for a secret; Run, for a flow used as a subflow). To stop new flows from using an item, take that action away; flows that already use it keep working.

## 9. Machine file access

A **machine** is something that works on files while a flow runs, with no person at the keyboard:

- an agent;
- a code node: a Python node, the code of a webhook trigger, the code before or after a decision table;
- a File Extractor node or an Audio node.

Each machine has **one file access list**: the files and folders it may touch. Each row is a file or a folder with four switches:

| Switch | The machine may |
|---|---|
| List | see the names inside a folder |
| View | read the file |
| Edit | change or add files |
| Delete | delete files |

Each switch is **allow**, **deny** or not set. A folder row covers everything inside. **Deny wins** over allow.

**Known limit: a deny on a folder hides its content, not its file names in a deep listing.** Example: the agent Accountant may List and View `/contracts/`, and its list denies View on `/contracts/hr/`. When Accountant lists `/contracts/` with all its subfolders, it still sees the name `hr/salaries.pdf`, but it cannot open the file. A plain listing of `/contracts/hr/` is refused. The storage server's permission format causes this. **What to do:** if the file names themselves are sensitive, move the folder outside the folders the machine may list.

Where you find the list:

- **Agent**: on its **surface** (the agent's settings page for what it may use). The agent gets these files in every flow that uses it.
- **Agent or task node in a flow**: on the node's own surface. Use it to narrow the agent for this one flow. Example: the agent Accountant may View `/finance/`. In the flow Refund bot, the Accountant node denies View on `/finance/payroll/`. In Refund bot, Accountant reads `/finance/` but not the payroll folder.
- **Code node, File Extractor node, Audio node**: in the node's panel. File Extractor and Audio nodes have View only.
- Files are no longer attached to a flow. The editor's **Files** button shows a read-only summary of every file and folder the flow's nodes use, and what each node may do.

**You cannot give a machine more than you have.** To allow a switch, you need:

| Switch | You need on the file or folder |
|---|---|
| List, View | View |
| Edit | Edit (and Create, on a folder) |
| Delete | Delete |

- On a folder, you need that action on **everything inside it**. If one file inside is hidden from you, you cannot allow the folder.
- Deny and "not set" are always allowed. Removing a deny counts as allowing.
- A switch you cannot allow is greyed, with a note that names the missing action.
- This is checked when you save. It is also checked when you change the code of a node that has file access, when you attach a surface to a node, and when you allow a Python tool that uses storage.

Why: a machine runs for everyone who can run the flow. If you could give it Edit on `/hr/`, anyone with Run on the flow could change `/hr/` through it.

Example: you have View on `/finance/`, but the folder `/finance/payroll/` inside it is hidden from you. You cannot allow View on `/finance/` for the agent Accountant: the machine would read files you cannot see. You can allow View on `/finance/reports/`, which you can see in full.

**What to do** when a switch is greyed or the save is refused:

- Allow a smaller folder, or single files, that you can see in full.
- Or ask an admin who holds the action to set the switch.
- Or ask an admin to give your role the missing action on the named files.

**Size limit.** The list is turned into one storage permission, and the storage server accepts at most 4096 bytes for it. **Each single file takes space; a folder takes about as much as one file, however many files are inside.** About 40 single files fit. A longer list is refused when you save: "Too many single files — grant their folder instead". **What to do:** put the files in a folder and allow the folder.

**Python tools.** A Python tool runs with the file access of every agent that allows it. To change its code or libraries, you need the file actions of all those agents. Otherwise: `Can't edit 'CSV parser': it runs with file access you don't have`. You can still rename it, or copy it and edit the copy.

## 10. Who can run a flow

**Run is the column "Use" on the Flows row of the role editor.** Example: to let the role Support run only the flow Refund bot, tick Use (and View) on Refund bot, and leave Use off in the Default Actions for flows.

| You want to | You need on the flow |
|---|---|
| Start a run | Run |
| Start a run and set the flow's shared (persistent) variables | Run and Edit |
| Stop a run | Run |
| See runs and their output | View |
| Test-run from a trigger node | Edit and Run |
| Delete a run | Delete |

Shared variables are values a flow keeps from one run to the next. Without Edit, the run still starts, but values you send for those variables are ignored: the run uses the stored values.

A flow runs **the same for everyone** who can run it. The runner's own file access does not matter: the flow uses the file access saved on its machines. So a runner may see file content in the run output that they cannot open in Files.

## 11. Changing a secret or a trigger key

Trigger nodes (webhook, Telegram, schedule) start runs by themselves. So changes that can start a flow need **Run** on that flow:

| Change | Needs |
|---|---|
| Add or change a trigger node in a flow | Edit and Run on that flow |
| Delete a trigger node | Edit on the flow |
| Change a webhook trigger (its key, path or Online switch) | Run on **every** flow that uses it |
| Change a secret's value ("Change value") | Edit on the secret, and Run on **every** flow whose trigger uses that secret (a webhook key, a Telegram secret token, a Telegram bot key) |

Example: the secret Telegram bot key is used by the trigger of the flow Refund bot. A role with Edit on the secret but without Run on Refund bot cannot change the value. The app shows the title "Run permission required" and the message:

> Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or editing them requires the Run permission on their flows. You can't use the flow "Refund bot": your role does not have Use on it.

"Use" here is the Run column. Flows you cannot see are only counted.

**What to do:** ask someone with Run on every flow named (and on the ones you cannot see) to make the change, or ask an admin to give your role Run on those flows.

## 12. Copy, import, restore, recycle bin and versions

| Action | Needs |
|---|---|
| Copy a flow, agent, tool or knowledge source | View on the original, and Create for that type |
| Create a flow from a version | View on the flow, and Create for flows |
| Copy a flow that has trigger nodes | also Run in the Default Actions for flows |
| Import | Create for that type; replacing an item also needs Edit on it |
| Save a version | Edit on the flow |
| Restore a version | Edit on the flow (and Run, if it has trigger nodes) |
| Delete a version | Edit on the flow |
| Export | Export on each chosen item |

- A copy is a **new item**. The original's item rules are not copied. The "Apply to new …" setting applies.
- If the copy would use an agent, tool, knowledge source, secret or subflow that you cannot use, the copy is refused: `Can't copy: this flow uses the agent "Accountant", which you can't access.`
- File access you do not hold is **dropped from the copy**, with a warning, for example `Dropped view on 'reports/q1.csv' in 'Python node' — you do not hold it`.
- Restoring a version is refused if it would give a machine file access you do not hold. File access to files that no longer exist is dropped, with a warning.
- Export leaves out bundled items you cannot export, and lists them by name.
- Import reuses only items you can View. Otherwise it creates a copy.

**What to do** when a copy is refused because it uses an item you cannot access: ask an admin for View (Use, for a secret; Run, for a subflow) on that item, or ask someone who has it to make the copy. When a copy drops file access, set the file access of the new copy again, or ask someone who holds those file actions.

**Recycle bin.**

- You see a deleted item only if your role could View it.
- Restoring needs that View and Create for the type. Restoring a flow with trigger nodes also needs Run on it.
- Item rules stay with a deleted item. When it is restored, they apply again.
- When an item is purged, its rules are deleted. When a role is deleted, its rules are deleted.

## 13. Editing a role

A resource type with items has three kinds of rows. Each does one job:

| Row | What it shows | What a click changes |
|---|---|---|
| **The top row** (Flows) | ☑ when the Default Actions and every item have the action, ⊟ when some lack it, ☐ when none has it. | **Every item, existing and new.** A click on ☐ or ⊟ gives the action to the Default Actions and to every item; a click on ☑ removes it from both. Items you cannot see are included. |
| **Default Actions** (first row after you expand the type) | What a new item gets. | **New items only.** No existing item changes. |
| **An item row** (Refund bot) | What the role may do with that item. | That item only. |

- Expand a resource type to see its rows. Items in the recycle bin are not listed.
- Every row has the same columns as the top row. A dash means the row cannot hold that action: Create on a single flow, Use on an agent, Create on a file.
- Ticking any action also ticks View, on every row. On the top row that gives View to every item too.
- The switch "Apply to new …" sits on the Default Actions row ([section 5](#5-new-items)).
- **Reset to default** on an item gives it the Default Actions again (a file or folder: what its folder gives). For a folder with rules inside, the icon opens a small menu: "Reset this folder" or "Reset folder and N rules inside"; the second also resets rules you cannot see, and the rules of items in the recycle bin that would come back into that folder.
- **Reset all to default** resets every item of the type that you can see. For files it resets each top-level folder with the rules inside it; rules of top-level items you cannot see stay.
- The search box filters the items; the Default Actions row always stays. For files it searches the whole tree by name and shows the matches with the folders above them. A matched folder opens to everything inside it. Only the first 50 matches are shown.
- Nothing is saved until you press Save. A summary then shows what changes, for example "Removed Export from 12 flows and from some you can't see.", or "Existing flows keep their actions." when only the Default Actions changed. Items you cannot see are never counted.

**You cannot give more than you have.**

- You can give an action on an item only if you have it on that item.
- To give an action to every item with the top row, you need it on every item, including items you cannot see. If you lack it on one, the save is refused and names the items you can see.
- To add a Default Action, you need it in your own Default Actions. It reaches new items only: existing items keep what they had. For files you also need the action on every file and folder where you have ticks of your own, because a file can later be moved to a place where it follows the Default Actions.
- If your own (custom) role has "Apply to new …" **off** for a type, you cannot give another role Default Actions on new items of that type. That means you cannot turn the switch on, create a role with it on, or add Default Actions to a role that has it on. Example: your role Team leads has "Apply to new flows" off. You cannot turn it on for the role Support. Ask an admin whose role has it on, or who has a built-in role.
- Removing actions is always allowed.
- To assign a role to a member, the whole role must be within what you have.

A cell you cannot turn on is greyed.

**Duplicate role.** In the same organization the copy keeps the Default Actions, the settings and every item rule. In another organization it keeps only the Default Actions and the settings: "Per-item rules are not copied to another organization."

## 14. Limits

| Limit | Value |
|---|---|
| Items named in one refusal (when an action reaches many items) | 20; the rest are counted |
| Item rule changes in one role save | 5000 |
| Item rules per role | no limit |
| Single files in one machine's file access list | about 40, because the storage server accepts at most 4096 bytes of permissions per machine. Each single file counts; a folder counts about as one file and covers everything inside. A longer list is refused when saved: "Too many single files — grant their folder instead". |
| Wait for another save in the organization | 10 seconds, then "Another save in this organization is in progress. Try again in a moment." |

If an agent node combines several lists that are each fine but too long together, the run is refused when it starts, with the same message.

## 15. What changed after the upgrade

**No role lost access.** After the upgrade everything works as before, until an admin adds an item rule.

- Every role has "Apply to new …" on, and no item rules.
- Every action now needs View. Roles that had an action without View got View.
- Some actions moved: changing the content of an item (versions, documents, tool configurations, the realtime part of an agent) needs **Edit** on it, not Create or Delete. Adding a reference needs View on the item. To keep every **custom** role working, the upgrade added actions to custom roles (built-in roles were not changed by this step). For example:
  - A role that could edit or create flows can now run every flow, and view every agent, tool, knowledge source and file.
  - A role that could delete or create flows can now edit flows.
  - A role with Edit on files now also has Create on files (moving and renaming into a folder needs Create there).
  - A role with View on files that could add, change or delete knowledge sources now also has Export on files (importing files into a knowledge source needs Export).
  - The full list is in [roles_and_permissions.md](roles_and_permissions.md#release-notes--access-widened-on-upgrade).
  - Every widened role is written to the server log as a warning starting with `Access kept on upgrade: added=`, with the role and organization. Ask your system administrator for these lines to review and narrow those roles.
- Copy needs View on the original and Create, no longer Export. The built-in Member role can still copy.
- **One narrowing:** copying an MCP tool that has an auth secret needs Use on that secret.
- Secrets have a new action, **Edit**, for "Change value".

**Files and machines.**

- Files are no longer attached to flows, and code nodes no longer have Read / Write / Delete boxes. Each machine has a file access list, filled from the old attachments.
- Where the old setup could not be copied exactly, the machine got more, not less. This is logged.
- A file added to an agent's surface now reaches every flow that uses that agent.
- Python tools no longer get every file action by default. Tools that had it keep it, through a new row in the node's own surface. For an agent's chat, through a new surface named "Migrated file access (agent <id>)".
- A deny now also applies to Python tools.
- **Breaking:** a tool that read **another** node's files straight from storage stops working.
- Old attachments to files that were already in the recycle bin were not converted.
- A machine's file access list holds about 40 single files.

**Other changes.**

- Telegram triggers register with Telegram right after the save. If the server stops in between, the bot registers on the next save.
- While an import or a version restore runs, other saves that check permissions in the same organization may show "Another save in this organization is in progress. Try again in a moment."
- The result of a Python code run can be read only by the person who started the run.
- Audit pages (Flow Session Audit, User Actions Audit) and the Conversations inbox still show data of the whole organization to whoever has those permissions, including runs of flows they cannot View.
