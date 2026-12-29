"""What the import review lists from the flows of a file.

Registered with `register_review_projector` from `TablesConfig.ready()`.
"""

from import_export.enums import EntityType
from import_export.services.inspect_service import file_id, register_review_projector

from tables.import_export.secret_names import PYTHON_CODE_FIELDS, code_secret_names


def _has_code(value) -> bool:
    return value is not None and str(value).strip() != ""


def _text(entry: dict, key: str) -> str:
    value = entry.get(key)
    return "" if value is None else str(value)


# Every decision-table expression crew runs as Python; the file is untrusted, so a
# malformed shape is skipped, never raised on.
def _project_expressions(condition_groups) -> list:
    if not isinstance(condition_groups, list):
        return []
    labelled_values = []
    for group in condition_groups:
        if not isinstance(group, dict):
            continue
        group_label = f'Group "{_text(group, "group_name")}"'
        labelled_values.append((f"{group_label}: expression", group.get("expression")))
        labelled_values.append((f"{group_label}: manipulation", group.get("manipulation")))
        conditions = group.get("conditions")
        for condition in conditions if isinstance(conditions, list) else []:
            if isinstance(condition, dict):
                labelled_values.append(
                    (
                        f'{group_label}, condition "{_text(condition, "condition_name")}"',
                        condition.get("condition"),
                    )
                )
        # Crew pastes each field name into the code it runs, so the raw name is shown
        # in the code, never only in the label.
        for field_key, label, separator in (
            ("field_expressions", "field expression", " "),
            ("field_manipulations", "field manipulation", " = "),
        ):
            fields = group.get(field_key)
            if isinstance(fields, dict):
                labelled_values.extend(
                    (f"{group_label}: {label}", f"{name}{separator}{value}")
                    for name, value in fields.items()
                    if _has_code(value)
                )
    return [
        {"label": label, "code": str(value)} for label, value in labelled_values if _has_code(value)
    ]


def _project_flow_nodes(graphs: list, data: dict, *, org_id: int | None = None) -> list:
    items = []
    for graph in graphs:
        if not isinstance(graph, dict):
            continue
        flow_name = graph.get("name")

        nodes = graph.get("nodes")
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict):
                continue
            code_fields = {key: node[key] for key in PYTHON_CODE_FIELDS if node.get(key)}
            # Projected from any node carrying condition groups, whatever its
            # node_type says: a misspelled type must not hide code.
            expressions = _project_expressions(node.get("condition_groups"))
            if not code_fields and not expressions:
                continue
            item = {
                "kind": "flow_node",
                "flow_name": flow_name,
                "node_id": file_id(node),
                "node_name": node.get("node_name"),
                "node_type": node.get("node_type"),
                # Names only, per code field: which secrets each code would read.
                "secret_names": {
                    field: code_secret_names(python_code)
                    for field, python_code in code_fields.items()
                },
            }
            item.update(code_fields)
            if expressions:
                item["expressions"] = expressions
            items.append(item)

    return items


def register_tables_review_projectors() -> None:
    """Register the review projector of every entity type `tables` reviews."""
    register_review_projector(EntityType.GRAPH, _project_flow_nodes)
