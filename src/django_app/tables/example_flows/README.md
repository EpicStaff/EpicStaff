# Example flows

The read-only examples in Flows → Templates. Each example is a flow export file; users open
it on a read-only canvas and save it into their organization with "Save as flow". Nothing
about an example is stored in the database, so adding or changing one needs no code change
and no migration.

The folder holds:

- one `<slug>.json` per example: the `export.json` of a flow export;
- `catalog.json`: the labels (with fixed ids) and the examples;
- this README.

## Adding or changing an example

1. Build the flow in EpicStaff. Explain what it does and how to use it in **Graph Notes** on
   the canvas: the canvas is all a viewer sees, and the notes are where the example explains
   itself.
2. Export it with **"Include knowledge data" unchecked**, and take `export.json` out of the zip.
3. Save it here as `<slug>.json` and add one line to `catalog.json`.
4. Run the check, then open a pull request. CI validates the folder again.
5. The next release ships it inside the Django image.

An invalid folder stops the Django container at startup, so always run the check first. It
reads only this folder, so no containers need to be running. From the repository root:

```
make django-manage CMD="check_example_flows"
```

A running Django process caches the catalog, so an edited file shows after a restart.

## `catalog.json`

```json
{
  "labels": [{"id": 1, "name": "Getting started", "color": "purple"}],
  "examples": [{"slug": "summarize-a-text", "file": "summarize-a-text.json", "label_ids": [1], "order": 1}]
}
```

- Label ids and slugs are unique. A label's colour is one of `default`, `purple`, `blue`,
  `green`, `orange`, `red`. Labels show in the order they are listed.
- A slug matches `^[a-z0-9]+(-[a-z0-9]+)*$` and is at most 100 characters long. It is the
  example's address (`/flows/templates/<slug>`), so do not change it once released.
- Every listed file exists, every label id an example uses is declared, and every `.json`
  file in this folder is listed.
- Examples show ordered by `order`, then by name. An example's name and description come
  from the flow itself.

## Rules for an example file

The check refuses a file that breaks one of these:

- It exports exactly one flow (`main_entity` is `Flow`) and converts to the current export
  version.
- Only these entity types: `Flow`, `AgentDefinition`, `Surface`, `PythonCodeTool`, `Venv`,
  `WebhookTrigger`. AI model configs, embedding configs, their models and tags, and flow
  labels may be in the file but are dropped when it is loaded: saving binds the
  organization's own AI models.
- Only these node types: Start, End, Graph Note, Python, Agent, Task, Decision Table,
  Classification Decision Table, Knowledge, File Extractor, Webhook Trigger, Schedule Trigger.
- No `epicstaff_secret(` marker anywhere, and no Python tool with `python_code_tool_config`
  values: both carry credentials.
- No surface links knowledge (shared surfaces, an agent's own surfaces, or a node's inline
  surface).
- Every Knowledge node has an index type (Naive RAG or Graph RAG); saving asks for a
  collection with a completed index of that type.
- No decision model prompt in a Classification Decision Table.
- Nothing the flow run would refuse, such as a refused template placeholder.
- Every node has a valid uuid that no other node uses.
- No virtual environment installs a custom library: the package is stored on the exporting
  instance, and no file carries it.

Two rules the file cannot show are checked in review (see the pull request template):

- No Python code that reads secrets: the secret links are never exported.
- No agent that relies on surface links to storage files: those links are never exported,
  so the saved flow would silently lack them.
