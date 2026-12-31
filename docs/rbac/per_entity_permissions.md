# Per-item permissions

This page is for organization admins and anyone who manages roles. It explains how a custom role can hold its own rule for one flow, agent, tool, knowledge source, secret, file or folder.

For the API, see [roles_and_permissions.md](roles_and_permissions.md). For the design decisions, see [adr/README.md](adr/README.md).

## Contents

0. [Words used on this page](#words-used-on-this-page)
1. [What an item rule is](#1-what-an-item-rule-is)
2. [Future permissions or item rule: which wins](#2-future-permissions-or-item-rule-which-wins)
3. [The permissions, kind by kind](#3-the-permissions-kind-by-kind)
4. [Files and folders](#4-files-and-folders)
5. [New items](#5-new-items)
6. [What you see for an item you cannot View](#6-what-you-see-for-an-item-you-cannot-view)
7. [Refusal messages](#7-refusal-messages)
8. [Attaching an agent, a tool or a file](#8-attaching-an-agent-a-tool-or-a-file)
9. [Flow files](#9-flow-files)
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
| **Future permissions** | What a role gets on a **future** item of a resource type. In the role editor this is the row "Future flow permissions" ("Future agent permissions", …; for files "Future file and folder permissions"). Existing items that are not marked Item-specific show the same permissions. Changing the future permissions changes new items only. | the role Support: Future flow permissions — View |
| **Item rule** (shown as **Item-specific**) | What a role may do with **one** item, when that differs from the future permissions. | the role Support: the flow Refund bot — View, Edit |
| **Hidden item** | An item your role cannot View. For you it does not exist. | the role Support cannot View the flow Payroll |
| **Run** | Start and stop a flow. **In the role editor, Run is the column "Use" on the Flows row.** | the role Support may run Refund bot: tick Use on Refund bot |
| **Use** (secrets) | Start using a secret in a flow, tool or setting. | put the secret Telegram bot key into a Telegram trigger |
| **Reference** | One item uses another. | the flow Refund bot uses the agent Accountant |
| **Trigger node** | A node that starts its flow by itself: on a webhook call, a Telegram message or a schedule. | the Telegram trigger of Refund bot |
| **Machine** | Something that works on files while a flow runs, with no person at the keyboard: an agent, a code node, a File Extractor node or an Audio node. | the agent Accountant reads invoices |
| **Flow files** | The one list of files and folders a flow may use, each with the permissions its machines may use there (List, View, Edit, Delete). Nothing in the flow reaches more. | the flow Monthly report has `reports/` with View and Edit |
| **Row** | One file or folder in Flow files, with its permissions. | `reports/` with View and Edit |
| **Pick** | A code, File Extractor or Audio node choosing a row of its flow's Flow files. The node gets that row's permissions. | the Python node Build report picks `reports/` |
| **Surface** | An agent's settings for what it may use: tools, knowledge sources and files (each permission allow, deny or not set). In a flow the agent gets only what both its surfaces and the Flow files give. | the surface of Accountant allows View on `finance/` |
| **Node's own surface** | The extra surface of one agent or task node in one flow. Its rows apply only to that node. | in Refund bot, the Accountant node denies View on `finance/payroll/` |
| **"You cannot give more than you have"** | You can only give a role, a flow or a machine permissions you hold yourself on that item. | you can give the flow Monthly report View on `finance/` only if you can View `finance/` and everything inside it |
| **Drop box** | A folder where a role may upload but not look. | the role Applicants may upload into `/cv/` but sees nothing there |

## 1. What an item rule is

A role has one row of permissions per resource type, for example "Future flow permissions: View, Edit". These are the role's **future permissions**. A new item of that type gets them, and every existing item that is not marked Item-specific has the same permissions.

An **item rule** is a set of permissions for **one** item that differs from the future permissions. The role editor marks such an item **Item-specific**; its hover says "This flow has its own permissions, different from the future flow permissions."

Use an item rule when one item must differ from the rest:

- The role Support may edit the flow Refund bot, but must not see the flow Payroll.
- The role Analysts may view every file, but may edit only the folder `/finance/drafts/`.
- The role Support may use the secret Telegram bot key, but no other secret.

Who can have item rules:

- **Custom roles only.** Built-in roles (Viewer, Member, Org Admin …) never get item rules. If one person needs special access, give them a custom role. "Duplicate role" makes a copy to start from.
- There are no rules for single users.
- A superadmin can do everything, as before.

Item rules exist for six kinds of items: flows, agents, tools (Python and MCP), knowledge sources, secrets, and files and folders. Every other resource type works as before.

## 2. Future permissions or item rule: which wins

**The item rule wins, completely.** It replaces the future permissions for that item. It is never added to them.

| Role Support | Flow Refund bot | Flow Payroll | Any other flow |
|---|---|---|---|
| Future flow permissions: View | rule: View, Edit | rule: no permissions | — |
| Result | View, Edit | hidden | View |

- A rule may give **more** than the future permissions (Edit on Refund bot) or **less** (nothing on Payroll).
- A rule with **no permissions** hides the item from the role.
- An item is **Item-specific** only while its permissions differ from the future permissions. Tick it back to the same permissions and the Item-specific mark goes away; no rule is kept. The reset icon on the item does the same in one click.
- **Changing the future permissions never changes an existing item.** It changes what new items get. Example: Support has the future flow permissions View and 50 flows. You untick View in the row "Future flow permissions": the 50 flows keep View and are now marked Item-specific, and a new flow gets nothing. Tick View again and the marks go away.
- To change **every** item at once, use the top row of the resource type ([section 13](#13-editing-a-role)).
- An item in the recycle bin is kept too: restored later to where it was, it has the permissions it had. The one exception is a built-in tool that every organization shares: it cannot have permissions of its own and always follows the future permissions.
- **Every permission needs View.** Ticking any permission also ticks View. Unticking View clears the row. The one exception is a folder with only Create (a drop box, see [section 4](#4-files-and-folders)).

## 3. The permissions, kind by kind

**On flows, the column "Use" in the role editor means Run.** This page calls it Run; the role editor and some messages say Use.

| Kind | View | Edit | Delete | Export | Use / Run |
|---|---|---|---|---|---|
| Flow | open it, see its runs, versions and assistant chat | change nodes, save, restore or delete versions | delete the flow and its runs | export it | **Run**: start and stop runs, add or change trigger nodes and the approvers of Human approval nodes |
| Agent | open it, chat with it | change it, its realtime part and the surfaces it owns (surfaces also need the Surfaces permission) | delete it | export it | — |
| Tool (Python or MCP) | open it | change it | delete it | export it | — |
| Knowledge source | open, preview, search | add, change or remove documents; create or re-index a RAG | delete it, with its documents | export or download documents | — |
| Secret | see its name in lists and pickers (never the value) | change its value ("Change value"; the name never changes) | delete it | — | **Use**: start using it in a flow, tool or config |
| File or folder | open, preview, search | rename, move, replace by upload | delete | download | — |

- **Create** comes only from the future permissions of the whole type: an item rule cannot give it. Files are the exception: Create is set per folder.
- Content of an item follows the item: nodes, runs and versions follow their flow; documents follow their knowledge source. Reading content needs View on the item; changing it needs Edit on the item. Deleting a flow's runs needs Delete on the flow.
- Built-in tools are shared by every organization. They cannot have item rules, and nobody can delete them.

## 4. Files and folders

A rule on a folder also applies to **everything inside it**, at any depth. The nearest rule wins.

Example for the role Analysts, future file and folder permissions: View.

| Item | Rule | Result |
|---|---|---|
| `/finance/` | View | View |
| `/finance/report.pdf` | — | View (from `/finance/`) |
| `/finance/drafts/` | View, Edit, Create | View, Edit, Create |
| `/finance/drafts/q1.xlsx` | — | View, Edit (from `/finance/drafts/`) |
| `/hr/` | no permissions | hidden, with everything inside |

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

A new flow, agent, tool, knowledge source or secret gets the **future permissions** of every role. Nothing is stored for it: it has no item rule, so each role's future permissions apply.

Example: the future flow permissions of the role Support are View. An admin creates the flow Payroll; every Support member sees it at once.

- Copies, imports and the quickstart make new items too: they get the future permissions, never the original's item rules.
- A new file or folder takes the rule of the folder it lands in ([section 4](#4-files-and-folders)). A top-level one gets the future file and folder permissions.
- A role you create gets nothing on the items that already exist: its future permissions reach new items only. The create dialog shows the existing items without permissions (tagged "No access" once the future permissions hold any) until you tick them, or tick the top row to give every item ([section 13](#13-editing-a-role)).
- A later change of the future permissions does not reach existing items either ([section 2](#2-future-permissions-or-item-rule-which-wins)).
- Every role whose future permissions hold View sees each new item. To keep one group from seeing what another group creates, put the groups in separate organizations.

## 6. What you see for an item you cannot View

An item you cannot View behaves as if it does not exist:

- It is not in any list or search. The one exception is the dashboard: it is organization-wide, and whoever holds the Dashboard permission sees every flow there by name, with its run numbers and the names of its active trigger nodes, and the organization's totals of agents, tools, knowledge sources, files, model configurations, users, roles and plugins.
- Opening it gives "not found", the same as for an item that never existed.

You still see the **name** of an item you cannot View when something you can see uses it. For example, you can open the flow Refund bot, which uses the agent Accountant that you cannot see:

- The agent node shows "Accountant" with a lock. You cannot open the agent or see its settings.
- Delete warnings, the recycle bin and export reports name such items too.
- The version history shows "(No access)" for an item you cannot see, and "(Deleted)" for one that is gone.

You cannot replace or remove a secret you cannot see from a form; it stays as it is when you save.

Names of flows, agents and tools are unique in an organization. If you create a flow called "Payroll" and a hidden flow already has that name, you get "already exists".

## 7. Refusal messages

If you can see an item but lack the permission, the request is refused with a message that names the item and the permission:

- `You can't edit the flow "Refund bot": your role does not have Edit on it.`
- `You can't delete 3 flows: "Refund bot", "Billing bot", "Intake".`

Messages about Run on flows say **Use**, because that is the column name: `You can't use the flow "Refund bot": your role does not have Use on it.` It means you lack Run on that flow.

A refusal names **at most 20** items you can see, whether you named the items (a bulk delete) or the permission reached them (everything inside a folder, every flow that uses a trigger). The rest are told at the end:

- "… and 3 more." — 3 more items you can see.
- "It also affects some items you don't have access to." — items you don't have access to are never named and never counted. If nothing could be named, the sentence is "You can't do this: it affects some items you don't have access to."

Example: 25 flows use a webhook trigger. You can see 23 of them and you have Run on none. Changing the trigger is refused with:

> Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or editing them requires the Run permission on their flows. You can't use 20 flows: "Billing bot", "Intake", *(18 more names)*. … and 3 more. It also affects some items you don't have access to.

Some refusals have a message of their own, for example `Can't edit 'CSV parser': it runs with file access you don't have`. The app then adds the items after "Not allowed:", ending with " … and N more" and ", and some you don't have access to" (or " … and some you don't have access to" when there is no "more" part). When it can name no item, it adds "Not allowed: some items you don't have access to."

The request is all or nothing: if one item is refused, nothing is done. **What to do:** ask an admin to give your role the missing permission on the named items, or leave those items out of the request.

**Save in progress.** Some saves check permissions on files and secrets (node saves, imports, copies, restores). In one organization these run one at a time. If another such save takes longer than 10 seconds, you see:

> Another save in this organization is in progress. Try again in a moment.

Nothing was saved. Try again. The flow editor keeps your changes.

## 8. Attaching an agent, a tool or a file

When you **add** a reference, you need a permission on the item you attach:

| You attach | You need on it |
|---|---|
| an agent, a tool, a knowledge source or a file | View |
| a secret | Use |
| a flow as a subflow | View and Run |

- References that are already there keep working when you save, even if you lost access to the item.
- Access is checked when you save, not when the flow runs. A flow keeps using an agent even after its author lost View on it.
- If the item is hidden from you, the save says it was not found.

Example: the role Support has View on the agent Accountant. A Support member can add Accountant to the flow Refund bot. A role without View on Accountant cannot.

**What to do:** to let a role build flows with an agent, tool, knowledge source or file, give the role View on that item (or Use, for a secret; Run, for a flow used as a subflow). To stop new flows from using an item, take that permission away; flows that already use it keep working.

## 9. Flow files

A **machine** is something that works on files while a flow runs, with no person at the keyboard:

- an agent (in an agent node or a task node);
- a code node: a Python node, the code of a Webhook Trigger node, the code before or after a Classification Decision Table;
- a File Extractor node or an Audio node.

### The flow's list

**Flow files** are the one list of files and folders a flow may use, and how. Open it with the **Flow files** button in the flow editor's toolbar. Nodes of a flow can use only the files and folders listed there. Each row is a file or a folder with four permissions:

| Permission | Machines of the flow may |
|---|---|
| List | see the names of everything inside a folder, at any depth. A file has no List: the list shows "–" |
| View | open a file by its name. View does not list a folder |
| Edit | change files; on a folder, change and add files anywhere inside |
| Delete | delete files; on a folder, anywhere inside, except files closed by their own row |

Each permission is ticked or not. **Only a ticked permission is given:** a permission not ticked is closed. There is no deny in Flow files: a row with nothing ticked closes its file or folder.

- A folder row covers everything inside it, also files added later. Example: the flow *Monthly report* has the folder `inbox/` with View. A file uploaded to `inbox/` next week can be read by the flow at once. The "?" next to the Resource column says so; a folder with a row inside that holds different ticks is tagged "Items inside differ".
- **The closest row decides.** A file or folder with its own row is decided by that row alone; without one, by the nearest folder row above it. Example: *Monthly report* has `reports/` with View and Edit, and `reports/q1.csv` with nothing ticked. The flow may change `reports/2026.csv`, but not open `reports/q1.csv`.
- A folder without its own row, listed because a row lies inside it, shows the ticks of the folder row that decides it, greyed, with "Inherited from reports" after its name. If that folder row is one you can't see, it says "Inherited from a folder you can't see". A file without its own row is not listed.
- A row you add inside a folder starts with the ticks the folder row gives it, so adding a row changes nothing until you change a tick. A row with no folder row above it starts with nothing ticked.
- A file or folder is in the list once.
- Changes to Flow files are saved with the flow, so they need Edit on the flow.
- A subflow uses its own Flow files, not those of the flow that calls it.

### Who may tick what

**You cannot give a flow more than you have.** To tick a permission you need:

| Permission | You need on the file, or on the folder and everything inside it |
|---|---|
| List, View | View |
| Edit | Edit (and Create, on a folder) |
| Delete | Delete |

- On a folder you need the permission on **everything inside it**. Example: you have Edit on `reports/`, but the file `reports/salaries.xlsx` inside it is hidden from you. You cannot tick Edit on `reports/`.
- **Taking access away needs nothing.** Anyone who may edit the flow can untick a permission, whoever ticked it. When you could not tick it back, the editor asks first, for example: "**Remove Edit on reports/?** You don't hold Edit there, so you won't be able to give it back." Example: in the flow *Monthly report*, Anna ticked Edit on `reports/`. Ben has only View on `reports/`. For Ben the Edit box is greyed for ticking; he can untick it after that question.
- **Removing a row resets the item to its folder.** Without its own row, the item takes the ticks of the folder row above it, which can give more. So removing a row is judged as giving what it opens. Before it, the editor asks the server what changes for each node and asks you, for example: "**Reset q1.csv to reports/?** Build report will get View and Edit on it." or "Build report loses View on it." When nothing changes, it does not ask. When access you can't see changes too, it adds "It also changes access you can't see." Removing a row with no folder row above it only takes access away.
- A row of a file you cannot View shows its name with a lock. You cannot change it, remove it or pick it, and your saves leave it as it is.
- A wider row reaches every node that uses it, at once. The editor asks first and names those nodes, for example: "**Give more access to 3 nodes?** These nodes use "reports/" and will get Edit on it: Build report, Clean up, Accountant."

A refusal names the row and the missing permission, for example:

> You can't give this flow Edit on the folder "reports/": your role lacks Edit on something inside it.

> You can't remove the file "reports/q1.csv" from this flow: your role lacks Edit on it.

### Code, File Extractor and Audio nodes

In the panel of such a node, the field **Files** picks rows of the flow's Flow files. A node gets nothing else, apart from its run's own folder (below).

- A code node gets what the flow's Flow files give at and under the rows it picks. Example: the flow *Monthly report* has the folder `reports/` with View and Edit. Its Python node *Build report* picks `reports/` and can read and write there. If the flow also has `reports/q1.csv` with nothing ticked, *Build report* cannot open `reports/q1.csv`: a pick never opens what the flow closes.
- The code before and the code after a Classification Decision Table pick their rows each on its own.
- A File Extractor or Audio node only reads: of what it picks, it gets View, nothing more. Example: the Audio node *Transcribe calls* in *Monthly report* picks `reports/`. It can read the files there, but not change them.
- A node picks a row, not a path inside it. Example: to let *Build report* use only `reports/2026/summary.csv`, add that file to Flow files as a row of its own and pick it.
- A row that gives nothing, on itself or anything inside it, is greyed in the picker: "Closed in this flow".
- **Picking is a grant.** To pick a row you need every permission the node gets through it: for a code node every permission the flow gives at and under the row, for a File Extractor or Audio node View. A row you may not pick is greyed, and its hover says why, for example: `Your role lacks Edit on "reports/" or on something inside it.` A save that picks it anyway is refused: `You can't use "reports/" in this node: your role lacks Edit on it or on something inside it.`
- Every run also has its own folder `sessions/<run id>/`, with every permission, for the files it makes.

### Agent and task nodes

An agent's files come from its **surfaces**: the general surfaces it uses (set on the agent page) and the node's own surface (set in the flow). In a surface each permission on a file or folder is **allow**, **deny** or not set. Only allow gives the permission.

- **Inside one surface the closest row decides**, as in Flow files: an item's own row, else the nearest folder row above it. Example: the surface Finance allows View on `finance/` and has the row `finance/q1.csv` with View not set. Through Finance the agent may open every file in `finance/` but `q1.csv`.
- **Across the agent's surfaces, deny wins.** Each surface is worked out on its own; then, per file and permission, a deny in any surface closes it, else an allow in any surface gives it. Not set closes nothing in another surface. Example: Finance denies View on `finance/hr/`; the surface Office allows View on `finance/hr/salaries.csv`. The agent cannot open `salaries.csv`. Had Finance left View on `finance/hr/` not set, it could, through Office.

In a flow, an agent gets only what **both** its surfaces and the flow's Flow files give, file by file and permission by permission. Examples:

- Flow files give `rep.txt` View. The agent's surfaces allow View, Edit and Delete on it. The agent may only View `rep.txt`.
- Flow files give `rep.txt` every permission. No surface of the agent names it. The agent gets nothing on `rep.txt`.
- The surface Finance allows View and Edit on `finance/` and denies View on `finance/hr/`. Flow files have `finance/` with View. The agent may open the files in `finance/`, except those in `finance/hr/`, and may change none of them.

- When the flow gives an agent less than its surfaces ask, the run goes on with what the flow gives: it is a warning, not an error. The node shows a yellow "Missing file access" badge, and its panel shows a collapsible table, for example "3 folders and 1 file: the agent gets less than its surfaces ask", with the columns Resource, Asked by and Asks for. Each permission the surfaces ask is an icon: dimmed when the flow gives it, bright when it does not. A file or folder inside a requested folder gets its own row when the flow closes it there (for example `reports/` gives View but `reports/q1.csv` has nothing ticked). Where access you can't see changes what is given, the row says "Affected by access you can't see". The Flow files dialog lists the same rows for every node under "Asked by nodes, not fully given by this flow (N)".
- To attach a surface to an agent or task node, remove one, or change the node's own surface, you need every permission the node newly gets **in this flow** with the save. Example: the flow *Refund bot* has `finance/2026/` with View. Attaching the surface Finance gives the Accountant node View on `finance/2026/`, so you need View on `finance/2026/` and everything inside it; Edit on `finance/` is not needed, because the flow does not give it. What the node keeps or loses needs nothing. A surface that gives nothing in this flow needs nothing.
- **Clearing a deny is giving.** A deny in one surface closes what other surfaces allow, so clearing it, removing its row, removing its surface from the node, moving that surface to the recycle bin or changing its owner agent needs the permissions the deny held back, whatever the other surfaces allow. On the agent page such a cell is greyed (its hover ends with "Clearing it needs your View on this folder"; the row's remove button says "Clearing its View deny needs your View on this folder"). Adding a deny is taking away: when you could not clear it again, the editor asks first, for example: "**Deny View on finance/hr/?** You don't hold View there, so you won't be able to clear this deny."
- On the agent page, removing a row inside a folder resets the item to the folder within that surface. The editor asks first when that changes something, for example: "**Reset theory.txt to general_folder/?** theory.txt will take View from general_folder/ in this surface." A surface reaches agents in many flows, so the question tells only the surface's own change.
- Outside a flow, for example in an agent's voice chat, the agent gets what its surfaces give.

**What storage cannot express.** The storage server applies a few shapes in its own way. The Flow files dialog lists them per node at the top, under a line such as "2 access notes":

- **Allowed inside a closed folder inside an allowed folder: stays closed.** Example: the agent Accountant may View `contracts/`, its surface closes View on `contracts/hr/`, and allows View on `contracts/hr/handbook.pdf`. Accountant cannot open `handbook.pdf`: a closed folder above it wins in storage. Note: "View allowed, yet storage can't open it: a folder above it is closed." **What to do:** open `contracts/hr/` and close the files in it one by one, or move `handbook.pdf` out of `contracts/hr/`.
- **A folder closed for listing still shows its file names in a deep listing.** Example: Accountant may List and View `contracts/`, and its surface closes List and View on `contracts/hr/`. When Accountant lists `contracts/` with all its subfolders, it still sees the name `hr/salaries.pdf`, but it cannot open the file. A plain listing of `contracts/hr/` is refused. Note: "Closed for listing, yet its file names show when the folder above is listed." **What to do:** if the file names themselves are sensitive, keep them out of the folders the agent may list.

### The node lock

A node that uses files you do not fully hold is **read-only** for you. "Uses" means what it gets through its picked rows (code, File Extractor and Audio nodes) or what it gets in the flow (agent and task nodes). The panel shows:

> You can't edit this node: it uses files your role doesn't have full access to.

- You can still move the node on the canvas, connect it to other nodes and delete it. Every other change is refused, renaming included: `You can't change this node: it uses files your role doesn't have full access to.`, followed by what your role lacks on the files you can see.
- Example: in *Monthly report*, the Python node *Build report* picks `reports/` with View and Edit. Ben has only View on `reports/`, so *Build report* is locked for Ben. He can move it or delete it, but not change its code.
- The lock also covers what a locked node runs on. Example: the agent node *Analyst* in *Monthly report* is locked for Ben. Ben then cannot change these, though he can still rename most of them and delete them:
  - **The agent** *Analyst* uses (Accountant): its name, instructions, models or limits. He can change its description.
  - **A surface** *Analyst* lists (Office): its instructions, tools or knowledge. He can rename it.
  - **A Python tool** *Analyst* may use: its name, description, arguments or code. He can change its labels.
  - **An MCP tool** *Analyst* may use: where it connects, which tool it calls, its name, secret or timeouts. He can change its labels.
  - **A knowledge source** *Analyst* searches: its name or description, which the agent reads.
  - **An LLM config** Accountant runs on (*Books model*): its model, endpoint, key, headers or settings. He can rename it.
  - **A custom model** *Books model* uses: he cannot rename it or move it to another provider.
  - **A System One config** a locked Classification Decision Table's prompt uses: its provider, model, key or LLM config.
  - **The organization's default models**: which config is the default agent model, when Accountant uses the default, and which is the default decision table model, when a locked decision table uses it.
  - **A virtual environment** that code with file access Ben lacks runs in: its libraries. He can rename it. The same holds for the versions of a custom library that such an environment has still to install.

  A locked Classification Decision Table locks the LLM configs its prompts run on in the same way. The refusal does not name *Analyst* or *Monthly report*. A flow in the recycle bin counts too. Not covered by this lock: an agent's voice chat, and a knowledge source's documents and search configs.
- Taking access away needs nothing. Ben may untick a row even when a node that picked it is locked for him through another row: the node only loses access.
- A copy Ben makes keeps only what he holds ([section 12](#12-copy-import-restore-recycle-bin-and-versions)).

### Why, and what to do

Why: a machine runs for everyone who can run the flow. If you could give it Edit on `hr/`, anyone with Run on the flow could change `hr/` through it.

**Checked when you save.** A flow runs with the same file access whoever starts it. A folder row also covers files added to the folder later, and files moved or role rules changed after the save are not checked again.

**What to do** when a box or a row is greyed, a node is locked or the save is refused:

- Use a smaller folder, or single files, that you can see in full.
- Or ask an admin who holds the permission to make the change.
- Or ask an admin to give your role the missing permission on the named files.

**Size limit.** What one machine gets is turned into one storage permission, and the storage server accepts at most 4096 bytes for it. **Each single file takes space; a folder takes about as much as one file, however many files are inside.** A row that closes a file or folder inside an open folder takes about as much as a file. About 40 single files fit. A node that picks more, or a node's own surface that lists more, is refused when you save: "Too many single files — grant their folder instead". **What to do:** put the files in a folder and use the folder.

**Python tools.** A Python tool runs with the file access of every agent that allows it. To change its code or libraries, you need the file permissions of all those agents. The same holds for its name, description and arguments, which tell the agent how to call it. Otherwise: `Can't edit 'CSV parser': it runs with file access you don't have`. You can still change its labels, or copy it and edit the copy.

## 10. Who can run a flow

**Run is the column "Use" on the Flows row of the role editor.** Example: to let the role Support run only the flow Refund bot, tick Use (and View) on Refund bot, and leave Use off in the future flow permissions.

| You want to | You need on the flow |
|---|---|
| Start a run | Run |
| Start a run and set the flow's shared (persistent) variables | Run and Edit |
| Stop a run | Run |
| See runs and their output | View |
| Test-run from a trigger node | Edit and Run |
| Delete a run | Delete |

Shared variables are values a flow keeps from one run to the next. Without Edit, the run still starts, but values you send for those variables are ignored: the run uses the stored values.

A flow runs **the same for everyone** who can run it. The runner's own file access does not matter: the flow uses the file access saved in it, that is its Flow files, its nodes' picks and its agents' surfaces ([section 9](#9-flow-files)). Example: Ben can run *Monthly report* but cannot View `reports/`. The node *Build report* still reads and writes `reports/` in his run. So a runner may see file content in the run output that they cannot open in Files.

## 11. Changing a secret or a trigger key

Trigger nodes (webhook, Telegram, schedule) start runs by themselves. So changes that can start a flow need **Run** on that flow:

| Change | Needs |
|---|---|
| Add or change a trigger node in a flow | Edit and Run on that flow |
| Delete a trigger node | Edit on the flow |
| Add or change the approvers of a Human approval node | Edit and Run on that flow, and View on Memberships |
| Change a webhook trigger (its key, path or Online switch) | Run on **every** flow that uses it |
| Change a secret's value ("Change value") | Edit on the secret, and Run on **every** flow whose trigger uses that secret (a webhook key, a Telegram secret token, a Telegram bot key) |

Example: the secret Telegram bot key is used by the trigger of the flow Refund bot. A role with Edit on the secret but without Run on Refund bot cannot change the value. The app shows the message:

> Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or editing them requires the Run permission on their flows. You can't use the flow "Refund bot": your role does not have Use on it.

"Use" here is the Run column. Flows you don't have access to are never named or counted: the message only says that it also affects some items you don't have access to.

**What to do:** ask someone with Run on every flow named (and on the ones you don't have access to) to make the change, or ask an admin to give your role Run on those flows.

## 12. Copy, import, restore, recycle bin and versions

| Action | Needs |
|---|---|
| Copy a flow, agent, tool or knowledge source | View on the original, and Create for that type |
| Create a flow from a version | View on the flow, and Create for flows |
| Copy a flow, or create a flow from a version, that has trigger nodes or approvers of Human approval nodes | also Run in the future flow permissions (for approvers, View on Memberships too) |
| Import | Create for that type; replacing an item also needs Edit on it |
| Save a version | Edit on the flow |
| Restore a version | Edit on the flow (and Run, if it has trigger nodes or changes the approvers of a Human approval node) |
| Delete a version | Edit on the flow |
| Export | Export on each chosen item |

- A copy is a **new item**. The original's item rules are not copied; it gets the future permissions ([section 5](#5-new-items)).
- If the copy would use an agent, tool, knowledge source, secret or subflow that you cannot use, the copy is refused: `Can't copy: this flow uses the agent "Accountant", which you can't access.`
- Export leaves out bundled items you cannot export, and lists them by name.
- Import reuses only items you can View. Otherwise it creates a copy.
- A file that names secrets can be imported only when you have Use on at least one secret. The import then uses a secret of your organization by its name only when you have Use on that secret. The others are listed as missing; a secret you cannot see is listed like one that does not exist.

**Flow files in copies, moves, exports and versions.**

- **Copy of a flow**, and a **new flow from a version**: each row of Flow files keeps only the permissions you hold. Every row stays, also one left with no permission: it keeps its file closed. Picks follow the rows. Agents in the copy get nothing you lack, because the rows are already lowered. Each drop is reported as a warning. Example: you copy *Monthly report*; its row `reports/q1.csv` has View and Edit, and you have only View there. The copy's row has View, and you see `Dropped edit on 'reports/q1.csv' in the flow files — you do not hold it`. Files you cannot View are reported together, without names: `Dropped permissions on some files you don't have access to in the flow files`.
- **Copy of an agent** on the agent page: its surfaces keep every row, with only the allows you hold; denies stay. A copy that would attach a shared surface giving permissions you lack is refused: `Can't copy: the surface "Finance" gives file access you don't hold.`
- **Paste of a node into another flow**: a pick stays only when the target flow has a row for the same file and you may pick it. Otherwise it is dropped and the editor says: "Some file picks were not pasted: this flow doesn't have those files or you can't use them." Example: you copy *Build report* from *Monthly report* and paste it into *Weekly report*, which has no row `reports/`. The pasted node picks nothing.
- **Moving nodes between flows** (extract to a subflow, unpack a subflow): the rows the moved nodes use travel with them. A file the target flow lacks gets a row with the same permissions; a file it already has keeps the target's row. The move is refused as a whole when the target's row has fewer permissions (the nodes would lose access), when you lack a permission of a row that would be added or picked, or when a moved node is locked for you: "Can't move: the nodes would lose file access, or you don't hold the file access they need." Example: you extract *Build report* into a new subflow; the subflow gets the row `reports/` with View and Edit, if you hold both.
- **Export** carries no Flow files and no picks. **Import** creates none: add the rows and picks again in the imported flow.
- **A version** keeps the flow's Flow files and each node's picks. **Restoring a version** is a save of the flow by you: it is refused when it gives a permission you lack (ticking it, or removing a row that kept it closed), adds a pick you may not make, or changes a locked node. Rows of files you cannot View stay exactly as they are now, whatever the version holds. Rows of files that no longer exist are dropped, with a warning. Example: a version of *Monthly report* has `reports/` with Edit; today the row has only View, and you lack Edit on `reports/`. Restoring that version is refused.

**What to do** when a copy is refused because it uses an item you cannot access: ask an admin for View (Use, for a secret; Run, for a subflow) on that item, or ask someone who has it to make the copy. When a copy drops file access, set the file access of the new copy again, or ask someone who holds those file permissions.

**Recycle bin.**

- You see a deleted item only if your role could View it.
- Restoring needs that View and Create for the type (for a file or folder: Create in the folder it comes back to). Restoring a flow with trigger nodes or approvers also needs Run on it, and restoring code that reads secrets needs Use on them.
- Item rules stay with a deleted item. When it is restored, they apply again.
- When an item is purged, its rules are deleted. When a role is deleted, its rules are deleted.
- Moving a **file or folder** to the recycle bin removes its rows from the Flow files of every flow, and the picks of those rows with them. Restoring the file does not bring them back. Example: you delete `reports/q1.csv`; the flow *Monthly report* loses its row `reports/q1.csv`, and *Build report* loses its pick of it. To use the restored file, add it to Flow files again and pick it.
- A **flow** in the recycle bin keeps its Flow files and picks, and has them again when it is restored. A new flow made from a version of a deleted flow follows the copy rule above.

## 13. Editing a role

A resource type with items has three kinds of rows. Each does one job:

| Row | What it shows | What a click changes |
|---|---|---|
| **The top row** (Flows) | ☑ when the future permissions and every item have the permission, ⊟ when some lack it, ☐ when none has it. | **Every item, existing and new.** A click on ☐ or ⊟ gives the permission to the future permissions and to every item; a click on ☑ removes it from both. Items you cannot see are included. |
| **Future flow permissions** (first row after you expand the type; for files "Future file and folder permissions") | What a new item gets. Its "?" says: "What this role gets on a future flow. Changing it does not change existing flows." | **New items only.** No existing item changes. |
| **An item row** (Refund bot) | What the role may do with that item. | That item only. |

- Expand a resource type to see its rows. Each time you expand it, its first page is loaded again: an item created meanwhile appears, and your unsaved changes stay. Items in the recycle bin are not listed.
- Every row has the same columns as the top row. A dash means the row cannot hold that permission: Create on a single flow, Use on an agent, Create on a file.
- Ticking any permission also ticks View, on every row. On the top row that gives View to every item too.
- The **reset icon** on an item gives it the future permissions again; its hover says, for example, "Reset Refund bot to the future flow permissions." A file or folder gets what its folder gives ("Reset q1.xlsx to finance/drafts/"); a top-level one, the future file and folder permissions. For a folder with rules inside, the icon opens a small menu: "Reset this folder" or "Reset folder and N rules inside"; the second also removes the rules inside that you can see, and those of items in the recycle bin that you could see once they come back into that folder. The permissions of items you cannot see do not change.
- **Reset all** (the reset icon at the end of the future permissions row) sets every item of the type that you can see back to the future permissions. Its hover says: "Reset all: Sets every flow you can see back to the future flow permissions and removes the permissions set on single flows." For files: "Reset all: Sets every file and folder you can see back to what it inherits and removes the permissions set on single files and folders." It reaches only items you can see: the permissions of an item you cannot see do not change, also inside a folder.
- The search box filters the items; the future permissions row always stays. For files it searches the whole tree by name and shows the matches with the folders above them. A matched folder opens to everything inside it. Only the first 50 matches are shown.
- Nothing is saved until you press Save. A summary then shows what changes, for example "Removed Export from 12 flows and from some you don't have access to.", or "Existing flows keep their permissions." when only the future permissions changed. Items you don't have access to are never counted.

**You cannot give more than you have.**

- You can give a permission on an item only if you have it on that item.
- To give a permission to every item with the top row, you need it on every item, including items you cannot see. If you lack it on one, the save is refused and names the items you can see.
- To add a future permission, you need it in your own future permissions. It reaches new items only: existing items keep what they had. For files you also need the permission on every file and folder where you have ticks of your own, because a file can later be moved to a place where it follows the future permissions.
- Removing permissions is always allowed.
- To assign a role to a member, the whole role must be within what you have.

A cell you cannot turn on is greyed.

**Creating a role.** The create dialog lists the items of the chosen organization, so you can set single items before the role exists. Changing the organization drops your item changes and keeps the future permissions you can give in the new one. While no organization is chosen, the dialog says "Choose an organization to see its items."

**Duplicate role.** In the same organization the copy keeps the future permissions and every item rule. In another organization it keeps only the future permissions: "Per-item rules are not copied to another organization." The whole copy must be within what you have, else it is refused.

## 14. Limits

| Limit | Value |
|---|---|
| Items named in one refusal (when a permission reaches many items) | 20; the rest of the items you can see are counted ("… and N more."), items you cannot see never are |
| Item rule changes in one role save | 5000 |
| Item rules per role | no limit |
| Single files one node picks from Flow files (each code slot on its own), or one node's own surface lists | about 40, because the storage server accepts at most 4096 bytes of permissions per machine. Each single file counts; a folder counts about as one file and covers everything inside. More is refused when saved: "Too many single files — grant their folder instead". |
| Wait for another save in the organization | 10 seconds, then "Another save in this organization is in progress. Try again in a moment." |

An agent or task node combines its surfaces with the Flow files. If that is too long together, although each surface fits, the run still starts: the agent's Python tools run without file storage, and the run shows the warning "The Python tools of this flow's agents have no access to file storage in this run." with the reason. A code node whose files are too long together is refused when the run starts, with the same message.

## 15. What changed after the upgrade

**No role lost a permission.**

- No role has item rules: its permissions per resource type are its future permissions and apply to every item.
- Every permission now needs View. Roles that had a permission without View got View.
- Some operations need another permission: changing the content of an item (versions, documents, the realtime part of an agent) needs **Edit** on it, not Create or Delete. Adding a reference needs View on the item. To keep every **custom** role working, the upgrade added permissions to custom roles (built-in roles were not changed by this step). For example:
  - A role that could edit or create flows can now run every flow, and view every agent, tool, knowledge source and file.
  - A role that could delete or create flows can now edit flows.
  - A role with Edit on files now also has Create on files (moving and renaming into a folder needs Create there).
  - A role with View on files that could add, change or delete knowledge sources now also has Export on files (importing files into a knowledge source needs Export).
  - The full list is in [roles_and_permissions.md](roles_and_permissions.md#release-notes--access-widened-on-upgrade).
  - Every widened role is written to the server log as a warning starting with `Access kept on upgrade: added=`, with the role and organization. Ask your system administrator for these lines to review and narrow those roles.
- Copy needs View on the original and Create, no longer Export. The built-in Member role can still copy.
- Some requests need more than before:
  - Copying an MCP tool that has an auth secret needs Use on that secret.
  - Changing a secret's value needs Run on every flow whose trigger nodes use it.
  - Running the code of a Python tool on its own needs Edit on that tool.
  - Giving a file permission in an agent's surface needs that permission on the file.
- Secrets have a new permission, **Edit**, for "Change value".

**Files and machines.**

- Files attached to a flow became that flow's **Flow files**. Each row got the permissions the flow's machines used on it: List and View when a node read the files, Edit when a code node could write, Delete when one could delete, and what the flow's agents could reach there. A file nothing used got List and View.
- The Read / Write / Delete boxes of code nodes became picks: every code node with a box, and every File Extractor and Audio node, picks every row of its flow.
- Where the old setup could not be copied exactly, the machine got more, not less. Example: in a flow where the Python node *Build report* had only Read and the Python node *Clean up* had Write, both now pick rows with List, View and Edit. This is written to the server log as a warning starting with `Flow files over-grant:`.
- Surface rows were rewritten so that no row closes what a folder row above it allows, and a deny on a folder also holds for the rows inside it. A folder whose View let the agent list it has List. Some rows show ticks nobody set by hand: they show what the agent already had.
- Python tools of agents keep every file permission they had, through a new row in the node's own surface. For an agent's voice chat, through a new surface named "Migrated file access (agent <id>)".
- Saved versions of a flow got Flow files and picks too, so their Flow files never give a node less than it had.
- Three changes take something away. Each is written to the server log as a warning starting with `Flow files, kept loss:`.
  - A deny on an agent's surface also applies to its Python tools.
  - **Breaking:** a Python tool reaches only its own node's files. A tool that read **another** node's files straight from storage stops working.
  - A file that was attached to a flow but already in the recycle bin gives nothing.
- What one node picks holds about 40 single files ([section 14](#14-limits)).

**Other changes.**

- Telegram triggers register with Telegram right after the save. If the server stops in between, the bot registers on the next save.
- While an import or a version restore runs, other saves that check permissions in the same organization may show "Another save in this organization is in progress. Try again in a moment."
- The result of a Python code run can be read only by the person who started the run.
- Audit pages (Flow Session Audit, User Actions Audit) and the Conversations inbox still show data of the whole organization to whoever has those permissions, including runs of flows they cannot View.
