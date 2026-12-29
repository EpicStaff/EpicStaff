"""Every routed viewset that starts export jobs has an export definition registered for it.

`ExportJobActionMixin` looks the definition up per request, because owner apps register
theirs from `ready()`. A viewset whose definition was never registered would therefore load
fine and fail only when someone posts to its `export-jobs` action. This walks every routed
view, so a new export-capable viewset without a registration fails here instead.
"""

from django.urls import URLPattern, URLResolver, get_resolver

from import_export.transfer_jobs.export_definitions import export_definition
from import_export.views.mixins import ExportJobActionMixin


def _routed_view_classes(patterns) -> set[type]:
    view_classes = set()
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            view_classes |= _routed_view_classes(pattern.url_patterns)
        elif isinstance(pattern, URLPattern):
            view_class = getattr(pattern.callback, "cls", None)
            if view_class is not None:
                view_classes.add(view_class)
    return view_classes


def _export_job_viewsets() -> list[type]:
    return sorted(
        (
            view_class
            for view_class in _routed_view_classes(get_resolver().url_patterns)
            if issubclass(view_class, ExportJobActionMixin)
        ),
        key=lambda view_class: view_class.__qualname__,
    )


def test_every_export_job_viewset_has_a_registered_definition_for_its_main_entity():
    viewsets = _export_job_viewsets()
    # The walk itself must find the export-capable viewsets, or the check below is empty.
    assert len(viewsets) >= 5, [viewset.__qualname__ for viewset in viewsets]

    unregistered = []
    for viewset in viewsets:
        main_entity = viewset.export_job_main_entity
        try:
            definition = export_definition(main_entity)
        except KeyError:
            unregistered.append((viewset.__qualname__, main_entity))
            continue
        assert definition.main_entity == main_entity, viewset.__qualname__

    assert unregistered == []
