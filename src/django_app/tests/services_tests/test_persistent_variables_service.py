"""PersistentVariablesService cases the run, Domain-save and copy endpoint tests do not reach.

Pinned elsewhere: a viewer's run takes the declared value from storage and a
`flows:update` caller overrides it (`api_tests/test_persistent_variables_run.py`),
Domain save seeds storage and rejects undeclared paths (same file), copy seeds from
the Domain defaults (`test_copy_version_seeding.py`), session end writes back the
declared paths (`test_redis_pubsub_persist.py`).
"""

import pytest

from tables.models.graph_models import (
    Graph,
    GraphOrganization,
    StartNode,
)
from tables.services.persistent_variables_service import PersistentVariablesService

svc = PersistentVariablesService()


def _domain(org_paths, defaults):
    return {
        "variables": defaults,
        "persistent_variables": {"organization": org_paths, "user": []},
    }


def _graph_with_start(default_org, *, flag, org_paths, defaults, org_stored=None):
    graph = Graph.objects.create(
        name="persist", org=default_org, enable_persistent_variables=flag
    )
    StartNode.objects.create(graph=graph, variables=_domain(org_paths, defaults))
    GraphOrganization.objects.create(graph=graph, persistent_variables=org_stored or {})
    return graph


MEMORY = {
    "org_paths": ["memory.company_facts"],
    "defaults": {"memory": {"company_facts": ""}},
    "org_stored": {"memory": {"company_facts": "stored"}},
}
COUNTER_WITH_LEGACY = {
    "org_paths": ["counter"],
    "defaults": {"counter": 0},
    "org_stored": {"counter": 5, "legacy": {"x": 1}},
}
DEEP_FACTS = {
    "org_paths": ["profile.memory.facts"],
    "defaults": {"profile": {"memory": {"facts": ""}}},
    "org_stored": {"profile": {"memory": {"facts": "stored"}}},
}
UNSTORED_TEMPLATE = {
    "org_paths": ["counter"],
    "defaults": {"counter": "{seed}", "seed": ""},
    "org_stored": {},
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("graph_spec", "payload", "allow_override", "expected"),
    [
        (
            MEMORY,
            {"memory": {"company_facts": "forged", "notes": 2}},
            False,
            {"memory": {"company_facts": "stored", "notes": 2}},
        ),
        (
            MEMORY,
            {"memory": "forged", "topic": "news"},
            False,
            {"memory": {"company_facts": "stored"}, "topic": "news"},
        ),
        (
            MEMORY,
            {"memory": None, "topic": "news"},
            False,
            {"memory": {"company_facts": "stored"}, "topic": "news"},
        ),
        (
            DEEP_FACTS,
            {"profile": {"memory": None, "name": "x"}},
            False,
            {"profile": {"memory": {"facts": "stored"}, "name": "x"}},
        ),
        (
            COUNTER_WITH_LEGACY,
            {"legacy": {"y": 2}},
            False,
            {"counter": 5, "legacy": {"x": 1, "y": 2}},
        ),
        (
            MEMORY,
            {"memory": {"company_facts": "seeded", "notes": 2}},
            True,
            {"memory": {"company_facts": "seeded", "notes": 2}},
        ),
        (UNSTORED_TEMPLATE, {"seed": "chosen"}, True, {"seed": "chosen"}),
    ],
    ids=[
        "keeps-siblings-of-declared-path",
        "drops-non-dict-ancestor",
        "drops-null-ancestor",
        "drops-non-dict-intermediate",
        "payload-merges-into-undeclared-stored-keys",
        "override-lets-payload-win",
        "override-leaves-unstored-declared-path-unset",
    ],
)
def test_build_run_variables_merges_storage_into_the_payload(
    default_org, graph_spec, payload, allow_override, expected
):
    graph = _graph_with_start(default_org, flag=True, **graph_spec)

    result = svc.build_run_variables(
        graph, None, payload, allow_persistent_override=allow_override
    )

    assert result.variables == expected


@pytest.mark.django_db
def test_build_run_variables_flag_off_passes_payload_through(default_org):
    graph = _graph_with_start(default_org, flag=False, **MEMORY)

    result = svc.build_run_variables(graph, None, {"memory": "anything"})

    assert result.variables == {"memory": "anything"}
    assert result.graph_user is None


@pytest.mark.django_db
def test_build_run_variables_does_not_mutate_payload(default_org):
    graph = _graph_with_start(default_org, flag=True, **MEMORY)
    payload = {"memory": {"company_facts": "forged", "notes": 2}, "topic": None}

    svc.build_run_variables(graph, None, payload)

    assert payload == {"memory": {"company_facts": "forged", "notes": 2}, "topic": None}


@pytest.mark.django_db
def test_build_run_variables_superadmin_has_no_graph_user(default_org, superadmin_user):
    graph = _graph_with_start(
        default_org, flag=True, org_paths=["counter"], defaults={"counter": 0},
        org_stored={"counter": 5},
    )

    result = svc.build_run_variables(graph, superadmin_user, {})

    assert result.graph_user is None
    assert result.variables == {"counter": 5}


@pytest.mark.django_db
def test_build_run_variables_member_gets_graph_user(default_org, regular_user):
    graph = _graph_with_start(
        default_org, flag=True, org_paths=["counter"], defaults={"counter": 0}
    )

    result = svc.build_run_variables(graph, regular_user, {})

    assert result.graph_user.graph_id == graph.id
    assert result.graph_user.organization_user.user_id == regular_user.id


class _FakeSession:
    def __init__(self, graph):
        self.graph = graph


@pytest.mark.django_db
def test_persist_writes_null_and_skips_paths_absent_from_the_results(default_org):
    """An explicit null is a value to persist; only a path that is absent is skipped."""
    graph = _graph_with_start(
        default_org,
        flag=True,
        org_paths=["counter", "context", "gone"],
        defaults={"counter": 0, "context": None, "gone": ""},
        org_stored={"gone": "kept"},
    )

    svc.persist_session_results(
        _FakeSession(graph), {"counter": 42, "context": None, "noise": 1}
    )

    assert GraphOrganization.objects.get(graph=graph).persistent_variables == {
        "counter": 42,
        "context": None,
        "gone": "kept",
    }


@pytest.mark.django_db
def test_persist_noop_when_flag_off(default_org):
    graph = _graph_with_start(
        default_org, flag=False, org_paths=["counter"], defaults={"counter": 0}
    )
    svc.persist_session_results(_FakeSession(graph), {"counter": 99})
    assert GraphOrganization.objects.get(graph=graph).persistent_variables == {}


@pytest.mark.django_db
def test_sync_preserves_remembered_value_of_still_declared_path(default_org):
    graph = Graph.objects.create(
        name="sync2", org=default_org, enable_persistent_variables=True
    )
    GraphOrganization.objects.create(graph=graph, persistent_variables={"counter": 5})
    # value-only Domain edit (default changed 0 -> 100), path still declared
    svc.sync_from_start_node(
        graph,
        _domain(["counter"], {"counter": 0}),
        _domain(["counter"], {"counter": 100}),
    )
    assert GraphOrganization.objects.get(graph=graph).persistent_variables == {
        "counter": 5
    }


@pytest.mark.django_db
def test_sync_drops_removed_path_and_clears_flag(default_org):
    graph = Graph.objects.create(
        name="sync3", org=default_org, enable_persistent_variables=True
    )
    GraphOrganization.objects.create(graph=graph, persistent_variables={"counter": 5})
    svc.sync_from_start_node(
        graph, _domain(["counter"], {"counter": 0}), _domain([], {"counter": 0})
    )
    graph.refresh_from_db()
    assert graph.enable_persistent_variables is False
    assert GraphOrganization.objects.get(graph=graph).persistent_variables == {}
