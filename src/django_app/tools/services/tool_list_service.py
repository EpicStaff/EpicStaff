"""The slim, filtered, sorted list of every tool an organization sees, Python and MCP in one.

One queryset per tool kind, both selecting the same columns in the same order, unioned so
the database sorts and pages the two kinds together. Usage never becomes a per-row subquery:
usage filters are `pk IN (<the org's links>)`, usage sorts order in Python on grouped totals,
and the per-bucket counts are loaded in grouped queries for the page alone, so a page costs
the same few queries whatever its size.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from functools import reduce
from operator import or_

from django.db import models
from django.db.models import (
    Case,
    Exists,
    F,
    IntegerField,
    JSONField,
    OuterRef,
    Q,
    QuerySet,
    Value,
    When,
)
from django.db.models.functions import Lower
from rbac.scoping.fields import org_visible_queryset
from tables.exceptions import UnknownToolLabelError
from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tables.services.tools_usage_service import usage_conditions, usage_counts

from tools.models import McpTool, PythonCodeTool
from tools.models.python_code_tool_models import normalize_tool_variables


class ToolType(models.TextChoices):
    CUSTOM = "custom"
    BUILT_IN = "built-in"
    MCP = "mcp"


class UsageBucket(models.TextChoices):
    AGENT_SURFACE = "agent_surface"
    SHARED_SURFACE = "shared_surface"
    INLINE_SURFACE = "inline_surface"


#: The usage filter value for tools no surface of the org attaches.
UNUSED = "unused"


class ToolSortOrder(models.TextChoices):
    DEFAULT = "default"
    LAST_MODIFIED = "last_modified"
    NAME_ASC = "name_asc"
    NAME_DESC = "name_desc"
    MOST_USED = "most_used"
    UNUSED_FIRST = "unused_first"


# Every sort ends on these, so equal rows go custom, built-in, MCP, then oldest first.
_TIE_BREAK = ("kind_group", "row_id")
_ORDERINGS = {
    ToolSortOrder.DEFAULT: ("kind_group", "sort_name"),
    ToolSortOrder.LAST_MODIFIED: ("-row_updated_at",),
    ToolSortOrder.NAME_ASC: ("sort_name",),
    ToolSortOrder.NAME_DESC: ("-sort_name",),
}
#: Usage sorts, ordered in Python by `usage_counts` totals: their sign on the total.
_USAGE_SORT_SIGNS = {ToolSortOrder.MOST_USED: -1, ToolSortOrder.UNUSED_FIRST: 1}

_NO_USAGE = dict.fromkeys(UsageBucket.values, 0)
_SETTING_INPUT_TYPES = ("user_input", "mixed")
_SETTING_VARIABLE_KEYS = ("name", "type", "description", "input_type", "required", "default_value")


@dataclass(frozen=True)
class ToolListQuery:
    """A validated tool list request. Empty lists mean "no filter"."""

    search: str = ""
    types: list[str] = field(default_factory=list)
    usage: list[str] = field(default_factory=list)
    label_ids: list[int] = field(default_factory=list)
    unlabeled: bool = False
    sort: ToolSortOrder = ToolSortOrder.DEFAULT


class ToolListQueryService:
    """Builds the tool list of one organization: rows, page labels and the unfiltered flags.

    Visibility: built-in Python tools (no org) for every org; custom Python and MCP tools
    of `org_id` only. Labels and usage only ever count the active org's rows.
    """

    def __init__(self, org_id: int):
        self.org_id = org_id

    def rows(self, query: ToolListQuery) -> QuerySet | list[dict]:
        """The filtered, sorted rows, ready to page.

        An unevaluated union queryset, or for a usage sort the evaluated list: a usage total
        in SQL is a correlated subquery per row, which cost seconds over a few thousand
        tools, so those sorts order on grouped totals in Python.

        Raises:
            UnknownToolLabelError: a ticked label is neither a tool label of the org nor built in.
        """
        label_filters = self._label_filters(query.label_ids)
        kinds = [
            self._python_rows(query, label_filters),
            self._mcp_rows(query, label_filters),
        ]
        # Validated types always select at least one kind.
        first, *others = [rows for rows in kinds if rows is not None]
        combined = first.union(*others, all=True) if others else first
        if query.sort in _USAGE_SORT_SIGNS:
            return self._sorted_by_usage(list(combined), _USAGE_SORT_SIGNS[query.sort])
        return combined.order_by(*_ORDERINGS[query.sort], *_TIE_BREAK)

    def to_items(self, rows: list[dict]) -> list[dict]:
        """Turn one page of `rows` into response items, loading their labels and usage in up to eight queries."""
        labels = self._page_labels(rows)
        usage = self._page_usage(rows)
        return [self._item(row, labels, usage) for row in rows]

    def flags(self) -> dict[str, bool]:
        """`has_tools` and `has_exportable_tools` for the org, ignoring every filter."""
        has_exportable = (
            PythonCodeTool.objects.filter(org_id=self.org_id, built_in=False).exists()
            or McpTool.objects.filter(org_id=self.org_id).exists()
        )
        has_tools = has_exportable or PythonCodeTool.objects.filter(built_in=True).exists()
        return {"has_tools": has_tools, "has_exportable_tools": has_exportable}

    # ---- rows ----

    def _python_rows(self, query: ToolListQuery, label_filters: list[set[int]]) -> QuerySet | None:
        wanted = {ToolType.CUSTOM, ToolType.BUILT_IN} & set(query.types or ToolType.values)
        if not wanted:
            return None
        rows = org_visible_queryset(PythonCodeTool, self.org_id)
        if len(wanted) == 1:
            rows = rows.filter(built_in=ToolType.BUILT_IN in wanted)
        secret_links = PythonCode.secrets.through.objects.filter(
            pythoncode_id=OuterRef("python_code_id"), secret__system=False
        )
        columns = {
            "row_kind": Value("custom"),
            "row_id": F("id"),
            "row_name": F("name"),
            "row_description": F("description"),
            "row_built_in": F("built_in"),
            "row_uses_secrets": Exists(secret_links),
            "row_updated_at": F("updated_at"),
            "row_variables": F("variables"),
            "kind_group": Case(When(built_in=True, then=Value(1)), default=Value(0)),
        }
        return self._finish(rows, PythonCodeTool, columns, query, label_filters)

    def _mcp_rows(self, query: ToolListQuery, label_filters: list[set[int]]) -> QuerySet | None:
        if query.types and ToolType.MCP not in query.types:
            return None
        columns = {
            "row_kind": Value("mcp"),
            "row_id": F("id"),
            "row_name": F("name"),
            "row_description": Value(""),
            "row_built_in": Value(False),
            # Feeds only the copy-blocked reason for custom code reading secrets.
            "row_uses_secrets": Value(False),
            "row_updated_at": F("updated_at"),
            "row_variables": Value([], output_field=JSONField()),
            "kind_group": Value(2, output_field=IntegerField()),
        }
        return self._finish(
            org_visible_queryset(McpTool, self.org_id), McpTool, columns, query, label_filters
        )

    def _finish(
        self,
        rows: QuerySet,
        model: type,
        columns: dict,
        query: ToolListQuery,
        label_filters: list[set[int]],
    ) -> QuerySet:
        """Apply the shared filters and select `columns` plus usage and sort keys, in one fixed order.

        A union matches columns by position, so both kinds must annotate the same names in
        the same order; every column is an annotation for that reason.
        """
        if query.search:
            rows = rows.filter(name__icontains=query.search)
        for label_ids in label_filters:
            rows = rows.filter(Exists(self._label_links(model).filter(label_id__in=label_ids)))
        if query.unlabeled:
            rows = rows.filter(~Exists(self._label_links(model).filter(self._visible_label_q())))
        if query.usage:
            used_in = usage_conditions(self.org_id, model)
            if query.usage == [UNUSED]:
                rows = rows.filter(~used_in["any"])
            else:
                rows = rows.filter(reduce(or_, (used_in[bucket] for bucket in query.usage)))
        rows = rows.annotate(**columns, sort_name=Lower("name"))
        return rows.values(*columns, "sort_name")

    def _sorted_by_usage(self, rows: list[dict], sign: int) -> list[dict]:
        usage = {
            (kind, tool_id): buckets
            for kind, model in (("custom", PythonCodeTool), ("mcp", McpTool))
            if any(row["row_kind"] == kind for row in rows)
            for tool_id, buckets in usage_counts(self.org_id, model).items()
        }
        for row in rows:
            # Kept on the row so `to_items` does not count the page again.
            row["row_usage"] = usage.get((row["row_kind"], row["row_id"]), _NO_USAGE)
        return sorted(
            rows,
            key=lambda row: (
                sign * sum(row["row_usage"].values()),
                *(row[column] for column in _TIE_BREAK),
            ),
        )

    # ---- labels ----

    def _label_filters(self, label_ids: list[int]) -> list[set[int]]:
        """Each ticked label with its descendants; a tool must carry one label of every set."""
        if not label_ids:
            return []
        children: dict[int | None, list[int]] = defaultdict(list)
        for label_id, parent_id in Label.objects.filter(
            self._visible_label_q(prefix=""), scope=Label.Scope.TOOL
        ).values_list("id", "parent_id"):
            children[parent_id].append(label_id)
        known = {label_id for ids in children.values() for label_id in ids}
        if not set(label_ids) <= known:
            raise UnknownToolLabelError()
        return [self._with_descendants(label_id, children) for label_id in dict.fromkeys(label_ids)]

    @staticmethod
    def _with_descendants(label_id: int, children: dict[int | None, list[int]]) -> set[int]:
        found = {label_id}
        pending = [label_id]
        while pending:
            for child_id in children.get(pending.pop(), ()):
                if child_id not in found:
                    found.add(child_id)
                    pending.append(child_id)
        return found

    def _visible_label_q(self, prefix: str = "label__") -> Q:
        """The org's own labels and the built-in ones; another org's label on a shared tool is not visible."""
        return Q(**{f"{prefix}org_id": self.org_id}) | Q(**{f"{prefix}org__isnull": True})

    @staticmethod
    def _label_links(model: type) -> QuerySet:
        """The tool-label through rows of the tool the outer query is on."""
        tool_column = f"{model.labels.field.m2m_field_name()}_id"
        return model.labels.through.objects.filter(**{tool_column: OuterRef("pk")})

    def _page_labels(self, rows: list[dict]) -> dict[tuple[str, int], dict[str, list[int]]]:
        ids_by_kind: dict[str, list[int]] = defaultdict(list)
        for row in rows:
            ids_by_kind[row["row_kind"]].append(row["row_id"])
        labels: dict[tuple[str, int], dict[str, list[int]]] = defaultdict(
            lambda: {"labels": [], "built_in_labels": []}
        )
        for kind, model in (("custom", PythonCodeTool), ("mcp", McpTool)):
            if not ids_by_kind[kind]:
                continue
            tool_column = f"{model.labels.field.m2m_field_name()}_id"
            links = (
                model.labels.through.objects.filter(self._visible_label_q())
                .filter(**{f"{tool_column}__in": ids_by_kind[kind]})
                .order_by("label_id")
                .values_list(tool_column, "label_id", "label__org_id")
            )
            for tool_id, label_id, label_org_id in links:
                bucket = "labels" if label_org_id is not None else "built_in_labels"
                labels[(kind, tool_id)][bucket].append(label_id)
        return labels

    def _page_usage(self, rows: list[dict]) -> dict[tuple[str, int], dict[str, int]]:
        usage: dict[tuple[str, int], dict[str, int]] = {}
        ids_by_kind: dict[str, list[int]] = defaultdict(list)
        for row in rows:
            if "row_usage" in row:
                usage[(row["row_kind"], row["row_id"])] = row["row_usage"]
            else:
                ids_by_kind[row["row_kind"]].append(row["row_id"])
        for kind, model in (("custom", PythonCodeTool), ("mcp", McpTool)):
            if ids_by_kind[kind]:
                for tool_id, buckets in usage_counts(self.org_id, model, ids_by_kind[kind]).items():
                    usage[(kind, tool_id)] = buckets
        return usage

    # ---- items ----

    @staticmethod
    def _item(
        row: dict,
        labels: dict[tuple[str, int], dict[str, list[int]]],
        usage: dict[tuple[str, int], dict[str, int]],
    ) -> dict:
        tool_labels = labels.get((row["row_kind"], row["row_id"]))
        return {
            "kind": row["row_kind"],
            "id": row["row_id"],
            "name": row["row_name"],
            "description": row["row_description"],
            "built_in": row["row_built_in"],
            "labels": tool_labels["labels"] if tool_labels else [],
            "built_in_labels": tool_labels["built_in_labels"] if tool_labels else [],
            "uses_secrets": row["row_uses_secrets"],
            "updated_at": row["row_updated_at"],
            "usage": usage.get((row["row_kind"], row["row_id"]), _NO_USAGE),
            "setting_variables": [
                {key: variable.get(key) for key in _SETTING_VARIABLE_KEYS}
                for variable in normalize_tool_variables(row["row_variables"])
                if variable.get("input_type") in _SETTING_INPUT_TYPES
            ],
        }
