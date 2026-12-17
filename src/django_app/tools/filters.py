from django_filters import rest_framework as filters

from tools.models import McpTool, PythonCodeTool


class IsFavoriteFilterMixin(filters.FilterSet):
    """Filters on the `is_favorite` annotation added by the viewset's
    get_queryset() (Exists() against the per-user favorite table). Not a real
    column, so it can't go through plain `filterset_fields` — it needs the
    `method=` form, filtering the already-annotated queryset directly.

    Must itself subclass FilterSet (not a plain mixin) — django_filters'
    FilterSetMetaclass only inherits `declared_filters` from base classes
    that went through the metaclass themselves, so a plain mixin's declared
    Filter would be silently dropped when combined with FilterSet below.
    """

    is_favorite = filters.BooleanFilter(
        method="filter_is_favorite",
        help_text="Filter tools by whether the current user has favorited them.",
    )

    def filter_is_favorite(self, queryset, name, value):
        return queryset.filter(is_favorite=value)


class PythonCodeToolFilter(IsFavoriteFilterMixin, filters.FilterSet):
    class Meta:
        model = PythonCodeTool
        fields = ["name", "python_code"]


class McpToolFilter(IsFavoriteFilterMixin, filters.FilterSet):
    class Meta:
        model = McpTool
        fields = ["name", "tool_name"]
