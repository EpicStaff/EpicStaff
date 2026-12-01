"""What a role may do on files and folders: the item's own rule, else the rule of the nearest
ancestor folder that has one, else the role's Default Actions."""

import pytest
from rest_framework.exceptions import NotFound

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions import kind_for
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Role, RoleFileEntityPermission, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.models import StorageFile
from tables.services.storage_service.db_sync import StorageFileSync
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

FILE = kind_for("file")
MASK = "entity_permissions_mask"
RULES_TABLE = "rbac_role_file_entity_permission"

READ, CREATE, UPDATE, DELETE, EXPORT, USE, LIST = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
    Permission.USE,
    Permission.LIST,
)
EVERY_BIT = 255
# The mask is written into the statement up to this many rules of the role, and read
# from the rule table per row beyond it.
RULES_WRITTEN_INTO_THE_STATEMENT = 1000


def make_role(org, name, files_default):
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type=ResourceType.FILES.value, permissions=int(files_default)
    )
    return role


def resolver_of(role, org):
    return EntityPermissionResolver(EffectivePermissions.from_role(role), org.id)


def store(org, *paths):
    """Put files and folders (paths ending with "/") into storage the way an upload does."""
    StorageFileSync.on_bulk_upload(
        org.id,
        files=[(path, 1) for path in paths if not path.endswith("/")],
        folders=[path for path in paths if path.endswith("/")],
    )


def stored(org, path):
    return StorageFile.objects.get(org=org, path=path)


def file_rule(role, org, path, mask):
    return RoleFileEntityPermission.objects.create(
        role=role, storage_file=stored(org, path), permissions=int(mask)
    )


def add_rules_on_other_folders(role, org, count):
    """Give the role `count` more rules, on folders no test looks into."""
    folders = StorageFile.objects.bulk_create(
        [
            StorageFile(
                org=org,
                path=f"other-teams/{number:04d}/",
                name=f"{number:04d}",
                item_type="folder",
                parent_path="other-teams/",
            )
            for number in range(count)
        ]
    )
    RoleFileEntityPermission.objects.bulk_create(
        [
            RoleFileEntityPermission(role=role, storage_file=folder, permissions=int(READ | EXPORT))
            for folder in folders
        ]
    )


def masks_of_rows(resolver, *paths):
    return dict(resolver.with_actions(FILE).filter(path__in=paths).values_list("path", MASK))


def viewable_paths(resolver):
    """What the role can view, the folders of `add_rules_on_other_folders` left out."""
    viewable = resolver.accessible(FILE).exclude(path__startswith="other-teams/")
    return set(viewable.values_list("path", flat=True))


def _asked_by_path(role, org, paths):
    return resolver_of(role, org).file_masks_for_paths(paths)


def _read_from_rows(role, org, paths):
    return masks_of_rows(resolver_of(role, org), *paths)


def _read_from_rows_of_a_role_with_many_rules(role, org, paths):
    add_rules_on_other_folders(role, org, RULES_WRITTEN_INTO_THE_STATEMENT + 1)
    return _read_from_rows(role, org, paths)


@pytest.fixture(
    params=[_asked_by_path, _read_from_rows, _read_from_rows_of_a_role_with_many_rules],
    ids=["by-path", "by-row", "by-row-with-many-rules"],
)
def masks(request):
    """Every way the masks of stored items are resolved; all must give the same answer."""

    def resolve(role, org, *paths):
        return request.param(role, org, paths)

    return resolve


@pytest.fixture
def support(acme):
    """The custom role "Support": on files it may View by default."""
    return make_role(acme, "Support", READ)


# ---- own rule, else the nearest folder rule, else the Default Actions ----


@pytest.mark.django_db
def test_file_inherits_from_nearest_folder_rule(acme, support, masks):
    store(acme, "finance/a.csv")
    file_rule(support, acme, "finance/", READ | UPDATE)

    assert masks(support, acme, "finance/a.csv") == {"finance/a.csv": 6}


@pytest.mark.django_db
def test_nearest_folder_wins_over_a_farther_one(acme, support, masks):
    store(acme, "finance/drafts/x", "finance/y")
    file_rule(support, acme, "finance/", READ)
    file_rule(support, acme, "finance/drafts/", READ | UPDATE)

    assert masks(support, acme, "finance/drafts/x", "finance/y") == {
        "finance/drafts/x": 6,
        "finance/y": 2,
    }


@pytest.mark.django_db
def test_folder_rule_decides_through_folders_that_have_no_rule(acme, masks):
    """The farther rule reaches a file three folders down, and replaces a wider default."""
    role = make_role(acme, "Support", READ | EXPORT)
    store(acme, "finance/2024/q1/report.csv")
    file_rule(role, acme, "finance/", READ | DELETE)

    assert masks(role, acme, "finance/2024/q1/report.csv", "finance/2024/q1/") == {
        "finance/2024/q1/report.csv": 10,
        "finance/2024/q1/": 10,
    }


@pytest.mark.django_db
def test_child_may_have_more_than_parent(acme, support, masks):
    store(acme, "finance/drafts/x")
    file_rule(support, acme, "finance/", READ)
    file_rule(support, acme, "finance/drafts/", READ | UPDATE | DELETE)

    assert masks(support, acme, "finance/", "finance/drafts/", "finance/drafts/x") == {
        "finance/": 2,
        "finance/drafts/": 14,
        "finance/drafts/x": 14,
    }


@pytest.mark.django_db
def test_own_file_rule_beats_folder_rule(acme, support, masks):
    store(acme, "finance/widened.csv", "finance/hidden.csv", "finance/plain.csv")
    file_rule(support, acme, "finance/", READ | UPDATE)
    file_rule(support, acme, "finance/widened.csv", READ | DELETE)
    file_rule(support, acme, "finance/hidden.csv", 0)

    assert masks(support, acme, "finance/widened.csv", "finance/hidden.csv", "finance/plain.csv") == {
        "finance/widened.csv": 10,
        "finance/hidden.csv": 0,
        "finance/plain.csv": 6,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("files_default", "expected"),
    [(READ, 2), (READ | CREATE | EXPORT, 19), (0, 0)],
    ids=["view", "view-create-export", "nothing"],
)
def test_no_rule_anywhere_gives_default(acme, masks, files_default, expected):
    role = make_role(acme, "Support", files_default)
    store(acme, "readme.txt", "finance/a.csv")

    assert masks(role, acme, "readme.txt", "finance/", "finance/a.csv") == {
        "readme.txt": expected,
        "finance/": expected,
        "finance/a.csv": expected,
    }


@pytest.mark.django_db
def test_folder_rule_with_no_actions_hides_everything_inside(acme, support, masks):
    store(acme, "hidden/a.csv", "hidden/deep/b.csv", "visible/c.csv")
    file_rule(support, acme, "hidden/", 0)

    assert masks(support, acme, "hidden/", "hidden/a.csv", "hidden/deep/", "hidden/deep/b.csv") == {
        "hidden/": 0,
        "hidden/a.csv": 0,
        "hidden/deep/": 0,
        "hidden/deep/b.csv": 0,
    }
    assert viewable_paths(resolver_of(support, acme)) == {"visible/", "visible/c.csv"}


@pytest.mark.django_db
def test_path_without_a_row_resolves_from_ancestors(acme, support):
    """An upload target: nothing is stored there yet, the folders above it decide."""
    store(acme, "finance/")
    file_rule(support, acme, "finance/", READ | UPDATE)
    resolver = resolver_of(support, acme)

    assert resolver.file_mask_for_path("finance/new.csv") == 6
    assert resolver.file_masks_for_paths(["finance/new/deeper/x.csv", "finance/new/", "elsewhere/y"]) == {
        "finance/new/deeper/x.csv": 6,
        "finance/new/": 6,
        "elsewhere/y": 2,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("folder_with_the_rule", "untouched"),
    [
        ("fin/", "finance/a.csv"),
        ("finance/", "finance.csv"),
        ("finance/", "finance-old/a.csv"),
        ("finance/", "archive/finance/a.csv"),
        # Characters that mean "anything" to LIKE are plain characters of a name.
        ("f_n/", "fan/a.csv"),
        ("100%/", "1000/a.csv"),
    ],
)
def test_similar_prefix_is_not_an_ancestor(acme, support, masks, folder_with_the_rule, untouched):
    store(acme, folder_with_the_rule, f"{folder_with_the_rule}inside.csv", untouched)
    file_rule(support, acme, folder_with_the_rule, READ | DELETE)

    assert masks(support, acme, f"{folder_with_the_rule}inside.csv", untouched) == {
        f"{folder_with_the_rule}inside.csv": 10,
        untouched: 2,
    }


@pytest.mark.django_db
def test_folder_stored_without_its_final_slash_decides_for_itself_only(acme, support, masks):
    """Such a row can only come from drift; its path must never be read as a prefix of names."""
    StorageFile.objects.create(org=acme, path="fin", name="fin", item_type="folder")
    store(acme, "finance/a.csv", "fin.csv")
    file_rule(support, acme, "fin", READ | DELETE)

    assert masks(support, acme, "fin", "finance/a.csv", "fin.csv") == {
        "fin": 10,
        "finance/a.csv": 2,
        "fin.csv": 2,
    }


@pytest.mark.django_db
def test_file_stored_with_a_final_slash_decides_for_itself_only(acme, support, masks):
    """Drift again: only a folder passes its rule on, whatever the path of a file looks like."""
    StorageFile.objects.create(org=acme, path="odd/", name="odd", item_type="file")
    store(acme, "odd/x.csv")
    file_rule(support, acme, "odd/", READ | DELETE)

    assert masks(support, acme, "odd/", "odd/x.csv") == {"odd/": 10, "odd/x.csv": 2}


@pytest.mark.django_db
def test_other_roles_rules_do_not_apply(acme, support, masks):
    finance = make_role(acme, "Finance", READ)
    store(acme, "finance/a.csv", "payroll/b.csv")
    file_rule(finance, acme, "finance/", READ | UPDATE | DELETE)
    file_rule(finance, acme, "payroll/", 0)

    assert masks(support, acme, "finance/a.csv", "payroll/b.csv") == {
        "finance/a.csv": 2,
        "payroll/b.csv": 2,
    }


@pytest.mark.django_db
def test_rule_travels_with_a_moved_folder(acme, support, masks):
    store(acme, "finance/a.csv")
    file_rule(support, acme, "finance/", READ | UPDATE)

    StorageFileSync.on_move(acme.id, "finance/", "archive/finance/")
    store(acme, "finance/a.csv")

    assert masks(support, acme, "archive/finance/a.csv", "finance/a.csv") == {
        "archive/finance/a.csv": 6,
        "finance/a.csv": 2,
    }


# ---- Create belongs to folders ----


@pytest.mark.django_db
def test_drop_box_mask(acme, support, masks):
    """A folder with Create only: the role uploads into it and sees nothing inside."""
    store(acme, "inbox/uploaded.csv", "inbox/batch/")
    file_rule(support, acme, "inbox/", CREATE)
    resolver = resolver_of(support, acme)

    assert masks(support, acme, "inbox/", "inbox/batch/", "inbox/uploaded.csv") == {
        "inbox/": 1,
        "inbox/batch/": 1,
        "inbox/uploaded.csv": 0,
    }
    assert resolver.is_drop_box(resolver.file_mask_for_path("inbox/")) is True
    assert resolver.can(FILE, stored(acme, "inbox/"), READ) is False
    assert viewable_paths(resolver) == set()


@pytest.mark.parametrize(
    ("mask", "expected"),
    [
        (CREATE, True),
        (CREATE | UPDATE, True),
        (READ | CREATE, False),
        (READ, False),
        (0, False),
    ],
    ids=["create-only", "create-without-view", "view-and-create", "view-only", "nothing"],
)
def test_drop_box_is_create_without_view(mask, expected):
    resolver = EntityPermissionResolver(EffectivePermissions(is_superadmin=True, role=None), 1)

    assert resolver.is_drop_box(int(mask)) is expected


@pytest.mark.django_db
def test_create_of_a_folder_rule_reaches_folders_and_never_a_file(acme, support, masks):
    """Create says "may put something into this folder": a file inside does not hold it."""
    store(acme, "shared/a.csv", "shared/team/b.csv")
    file_rule(support, acme, "shared/", READ | CREATE | UPDATE)
    resolver = resolver_of(support, acme)

    assert masks(support, acme, "shared/", "shared/team/", "shared/a.csv", "shared/team/b.csv") == {
        "shared/": 7,
        "shared/team/": 7,
        "shared/a.csv": 6,
        "shared/team/b.csv": 6,
    }
    # Nothing is stored at these paths: a new folder may be filled, and a new file is
    # asked of the folder it goes into.
    assert resolver.file_masks_for_paths(["shared/new/", "shared/new.csv"]) == {
        "shared/new/": 7,
        "shared/new.csv": 6,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "expected"),
    [("shared/", 31), ("shared/a.csv", 30), ("shared/team/", 31), ("shared/team/b.csv", 30)],
)
def test_stale_bit_of_a_rule_never_grants(acme, support, masks, path, expected):
    """A rule row holding every bit gives a file its four actions, a folder those and Create."""
    store(acme, "shared/a.csv", "shared/team/b.csv")
    file_rule(support, acme, "shared/", EVERY_BIT)

    assert masks(support, acme, path) == {path: expected}


@pytest.mark.django_db
def test_stale_bit_never_grants_on_the_item_that_holds_the_rule(acme, masks):
    role = make_role(acme, "Support", READ | USE | LIST | 32)
    store(acme, "own.csv", "by-default.csv")
    file_rule(role, acme, "own.csv", EVERY_BIT)

    assert masks(role, acme, "own.csv", "by-default.csv") == {"own.csv": 30, "by-default.csv": 2}


# ---- the recycle bin ----


@pytest.mark.django_db
def test_binned_folder_rule_is_ignored(acme, support, masks):
    """The rule stays with the binned folder; a new folder at the same path starts without it."""
    store(acme, "finance/a.csv")
    rule = file_rule(support, acme, "finance/", READ | UPDATE | DELETE)
    StorageFileSync.on_soft_delete(acme.id, "finance/", user=None)
    store(acme, "finance/a.csv")

    assert RoleFileEntityPermission.objects.filter(pk=rule.pk).exists()
    assert masks(support, acme, "finance/", "finance/a.csv") == {"finance/": 2, "finance/a.csv": 2}


@pytest.mark.django_db
def test_binned_file_rule_is_ignored(acme, support, masks):
    store(acme, "finance/a.csv")
    file_rule(support, acme, "finance/a.csv", 0)
    StorageFileSync.on_soft_delete(acme.id, "finance/a.csv", user=None)
    store(acme, "finance/a.csv")

    assert masks(support, acme, "finance/a.csv") == {"finance/a.csv": 2}


@pytest.mark.django_db
def test_binned_items_are_out_of_reach(acme, support):
    store(acme, "finance/a.csv")
    file_rule(support, acme, "finance/", READ | UPDATE)
    binned_file = stored(acme, "finance/a.csv")
    StorageFileSync.on_soft_delete(acme.id, "finance/", user=None)
    resolver = resolver_of(support, acme)

    assert list(resolver.accessible(FILE)) == []
    assert resolver.mask_of(FILE, binned_file) == 0
    assert resolver.pass_through_folder_paths("") == set()
    # The path is free again: it resolves like one nothing was ever stored at.
    assert resolver.file_mask_for_path("finance/a.csv") == 2


# ---- one organization ----


@pytest.mark.django_db
def test_rule_on_another_organizations_folder_does_not_apply(acme, beta, support, masks):
    """Both organizations store `finance/a.csv`; a rule lives on one row, not on a path."""
    store(acme, "finance/a.csv")
    store(beta, "finance/a.csv")
    # A rule can only be written inside one organization; even a stray one opens nothing.
    file_rule(support, beta, "finance/", EVERY_BIT)
    file_rule(support, beta, "finance/a.csv", EVERY_BIT)

    assert masks(support, acme, "finance/", "finance/a.csv") == {"finance/": 2, "finance/a.csv": 2}


@pytest.mark.django_db
def test_rule_in_another_organization_leads_nowhere(acme, beta, support):
    store(acme, "vault/a.csv")
    store(beta, "vault/shown.csv")
    file_rule(support, acme, "vault/", 0)
    file_rule(support, beta, "vault/shown.csv", READ)

    assert resolver_of(support, acme).pass_through_folder_paths("") == set()


@pytest.mark.django_db
def test_other_organizations_files_are_never_reached(acme, beta, support):
    store(acme, "finance/a.csv")
    store(beta, "finance/b.csv")
    file_rule(support, beta, "finance/", EVERY_BIT)
    beta_file = stored(beta, "finance/b.csv")
    resolver = resolver_of(support, acme)

    assert set(resolver.accessible(FILE).values_list("path", flat=True)) == {
        "finance/",
        "finance/a.csv",
    }
    assert resolver.mask_of(FILE, beta_file) == 0
    assert resolver.all_inside_have("finance/", DELETE) == (False, 1)


@pytest.mark.django_db
@pytest.mark.parametrize("rules_on_other_folders", [0, RULES_WRITTEN_INTO_THE_STATEMENT + 1])
def test_kind_keeps_a_rule_inside_the_organization_of_its_folder(
    acme, beta, support, rules_on_other_folders
):
    """Asked for rows of two organizations at once, the kind still matches a rule by organization."""
    store(acme, "finance/a.csv")
    store(beta, "finance/a.csv")
    file_rule(support, acme, "finance/", READ | UPDATE)
    add_rules_on_other_folders(support, acme, rules_on_other_folders)

    rows = FILE.with_actions(
        StorageFile.objects.filter(path="finance/a.csv"), role=support, default_mask=int(READ)
    )

    assert {row.org_id: row.entity_permissions_mask for row in rows} == {acme.id: 6, beta.id: 2}


# ---- many rules ----


def _tree_with_every_kind_of_rule(org, role):
    store(
        org,
        "finance/a.csv",
        "finance/drafts/x.csv",
        "finance/drafts/own.csv",
        "hidden/visible/v.csv",
        "hidden/h.csv",
        "inbox/uploaded.csv",
        "inbox/batch/",
        "f_n/inside.csv",
        "fan/a.csv",
        "plain/p.csv",
        "readme.txt",
    )
    file_rule(role, org, "finance/", READ)
    file_rule(role, org, "finance/drafts/", EVERY_BIT)
    file_rule(role, org, "finance/drafts/own.csv", READ | EXPORT)
    file_rule(role, org, "hidden/", 0)
    file_rule(role, org, "hidden/visible/", READ)
    file_rule(role, org, "inbox/", CREATE)
    file_rule(role, org, "f_n/", READ | DELETE)
    return 7


EXPECTED_MASKS_OF_THE_TREE = {
    "finance/": 2,
    "finance/a.csv": 2,
    "finance/drafts/": 31,
    "finance/drafts/x.csv": 30,
    "finance/drafts/own.csv": 18,
    "hidden/": 0,
    "hidden/h.csv": 0,
    "hidden/visible/": 2,
    "hidden/visible/v.csv": 2,
    "inbox/": 1,
    "inbox/batch/": 1,
    "inbox/uploaded.csv": 0,
    "f_n/": 10,
    "f_n/inside.csv": 10,
    "fan/": 18,
    "fan/a.csv": 18,
    "plain/": 18,
    "plain/p.csv": 18,
    "readme.txt": 18,
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("rule_count", "rows_query_reads_the_rule_table"),
    [(RULES_WRITTEN_INTO_THE_STATEMENT, False), (RULES_WRITTEN_INTO_THE_STATEMENT + 1, True)],
    ids=["at-the-limit", "one-past-it"],
)
def test_masks_are_the_same_on_both_sides_of_the_rule_limit(
    acme, rule_count, rows_query_reads_the_rule_table, django_assert_num_queries
):
    role = make_role(acme, "Support", READ | EXPORT)
    rules_in_the_tree = _tree_with_every_kind_of_rule(acme, role)
    add_rules_on_other_folders(role, acme, rule_count - rules_in_the_tree)
    resolver = resolver_of(role, acme)

    # The role's rules are read first, then the rows.
    with django_assert_num_queries(2) as captured:
        by_row = dict(
            resolver.with_actions(FILE)
            .exclude(path__startswith="other-teams/")
            .values_list("path", MASK)
        )
    by_path = resolver.file_masks_for_paths(EXPECTED_MASKS_OF_THE_TREE)

    assert by_row == EXPECTED_MASKS_OF_THE_TREE
    assert by_path == EXPECTED_MASKS_OF_THE_TREE
    assert (RULES_TABLE in captured.captured_queries[1]["sql"]) is rows_query_reads_the_rule_table


# ---- pass-through folders ----


@pytest.mark.django_db
def test_pass_through_folder_is_reported(acme, support):
    store(acme, "hidden/visible/v.csv")
    file_rule(support, acme, "hidden/", 0)
    file_rule(support, acme, "hidden/visible/", READ)

    assert resolver_of(support, acme).pass_through_folder_paths("") == {"hidden/"}


@pytest.mark.django_db
def test_pass_through_folders_are_the_hidden_ones_on_the_way_to_something_viewable(acme, support):
    store(
        acme,
        "vault/a/deep/shown.csv",
        "vault/a/deep/other.csv",
        "vault/b/nothing.csv",
        "sealed/drop/s.csv",
        "open/hidden-inside/x.csv",
        "open/o.csv",
        "inbox/in.csv",
    )
    file_rule(support, acme, "vault/", 0)
    file_rule(support, acme, "vault/a/deep/shown.csv", READ)
    file_rule(support, acme, "sealed/", 0)
    # A rule that gives no View shows nothing, so nothing leads to it.
    file_rule(support, acme, "sealed/drop/", CREATE | UPDATE)
    file_rule(support, acme, "open/hidden-inside/", 0)
    # `open/` holds a rule that gives View, and is viewable itself: nothing to pass through.
    file_rule(support, acme, "open/o.csv", READ | UPDATE)
    file_rule(support, acme, "inbox/", CREATE)
    resolver = resolver_of(support, acme)

    assert resolver.pass_through_folder_paths("") == {"vault/"}
    assert resolver.pass_through_folder_paths("vault/") == {"vault/a/"}
    # Written without its final "/", the folder is the same one.
    assert resolver.pass_through_folder_paths("vault/a") == {"vault/a/deep/"}
    assert resolver.pass_through_folder_paths("vault/a/deep/") == set()
    assert resolver.pass_through_folder_paths("open/") == set()
    assert resolver.pass_through_folder_paths("vault/b/") == set()


@pytest.mark.django_db
def test_folder_hidden_by_default_leads_to_a_file_with_its_own_rule(acme):
    role = make_role(acme, "Support", 0)
    store(acme, "finance/2024/report.csv", "finance-old/x.csv")
    file_rule(role, acme, "finance/2024/report.csv", READ | EXPORT)
    resolver = resolver_of(role, acme)

    assert resolver.pass_through_folder_paths("") == {"finance/"}
    assert resolver.pass_through_folder_paths("finance/") == {"finance/2024/"}


# ---- everything inside a folder ----


@pytest.mark.django_db
def test_all_inside_have_counts_blockers(acme, support):
    store(acme, "reports/a.csv", "reports/b.csv", "reports/c.csv")
    file_rule(support, acme, "reports/", READ | DELETE)
    file_rule(support, acme, "reports/b.csv", READ)
    resolver = resolver_of(support, acme)

    assert resolver.all_inside_have("reports/", DELETE) == (False, 1)
    assert resolver.all_inside_have("reports/", READ) == (True, 0)


@pytest.mark.django_db
def test_all_inside_have_looks_at_what_lies_inside_the_folder_only(acme, support):
    store(
        acme,
        "reports/a.csv",
        "reports/2024/b.csv",
        "reports-old/c.csv",
        "reports.csv",
        "100%/d.csv",
        "1000/e.csv",
    )
    file_rule(support, acme, "reports/2024/", READ | DELETE)
    file_rule(support, acme, "100%/", READ | DELETE)
    resolver = resolver_of(support, acme)

    # `reports/a.csv` alone; the folder itself, its namesakes and the rest are not inside.
    assert resolver.all_inside_have("reports/", DELETE) == (False, 1)
    assert resolver.all_inside_have("reports", DELETE) == (False, 1)
    assert resolver.all_inside_have("reports/2024/", DELETE) == (True, 0)
    assert resolver.all_inside_have("100%/", DELETE) == (True, 0)
    assert resolver.all_inside_have("nothing-here/", DELETE) == (True, 0)


@pytest.mark.django_db
def test_all_inside_the_root_is_the_whole_storage_of_the_organization(acme, beta, support):
    store(acme, "readme.txt", "finance/a.csv")
    store(beta, "beta-only.csv")
    file_rule(support, acme, "finance/", READ | DELETE)
    binned = "old.csv"
    store(acme, binned)
    StorageFileSync.on_soft_delete(acme.id, binned, user=None)
    resolver = resolver_of(support, acme)

    assert resolver.all_inside_have("", DELETE) == (False, 1)
    assert resolver.all_inside_have("", READ) == (True, 0)


# ---- hidden is missing ----


def _file_hidden_by_its_folder(acme, beta, support):
    store(acme, "vault/secret.csv")
    file_rule(support, acme, "vault/", 0)
    return stored(acme, "vault/secret.csv").id


def _file_hidden_by_its_own_rule(acme, beta, support):
    store(acme, "secret.csv")
    file_rule(support, acme, "secret.csv", 0)
    return stored(acme, "secret.csv").id


def _file_inside_a_drop_box(acme, beta, support):
    store(acme, "inbox/uploaded.csv")
    file_rule(support, acme, "inbox/", CREATE)
    return stored(acme, "inbox/uploaded.csv").id


def _drop_box_folder(acme, beta, support):
    store(acme, "inbox/")
    file_rule(support, acme, "inbox/", CREATE)
    return stored(acme, "inbox/").id


def _pass_through_folder(acme, beta, support):
    store(acme, "vault/shown.csv")
    file_rule(support, acme, "vault/", 0)
    file_rule(support, acme, "vault/shown.csv", READ)
    return stored(acme, "vault/").id


def _file_of_another_organization(acme, beta, support):
    store(beta, "beta.csv")
    return stored(beta, "beta.csv").id


def _file_in_the_recycle_bin(acme, beta, support):
    store(acme, "binned.csv")
    binned_id = stored(acme, "binned.csv").id
    StorageFileSync.on_soft_delete(acme.id, "binned.csv", user=None)
    return binned_id


def _file_that_does_not_exist(acme, beta, support):
    return 999_999_999


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_hidden_id",
    [
        _file_hidden_by_its_folder,
        _file_hidden_by_its_own_rule,
        _file_inside_a_drop_box,
        _drop_box_folder,
        _pass_through_folder,
        _file_of_another_organization,
        _file_in_the_recycle_bin,
        _file_that_does_not_exist,
    ],
)
def test_assert_can_raises_not_found_for_a_hidden_file(acme, beta, support, make_hidden_id):
    """Hidden is missing: the caller's own not-found, and nothing about the other items."""
    store(acme, "viewable.csv")
    hidden_id = make_hidden_id(acme, beta, support)
    not_found = NotFound("No such file.")

    with pytest.raises(NotFound) as error:
        resolver_of(support, acme).assert_can(
            FILE, [stored(acme, "viewable.csv").id, hidden_id], DELETE, not_found=not_found
        )

    assert error.value is not_found
    assert not isinstance(error.value, EntityPermissionDeniedError)


@pytest.mark.django_db
def test_assert_can_names_the_files_that_lack_the_action(acme, support, django_assert_num_queries):
    store(acme, "reports/a.csv", "reports/b.csv")
    file_rule(support, acme, "reports/", READ | DELETE)
    file_rule(support, acme, "reports/b.csv", READ)
    deletable, kept = stored(acme, "reports/a.csv"), stored(acme, "reports/b.csv")
    resolver = resolver_of(support, acme)

    # The role's rules, then the files.
    with django_assert_num_queries(2), pytest.raises(EntityPermissionDeniedError) as error:
        resolver.assert_can(FILE, [deletable.id, kept.id], DELETE, not_found=NotFound())

    assert error.value.extra_response_data == {
        "denied_entities": [
            {"entity_type": "file", "id": kept.id, "name": "b.csv", "action": "delete"}
        ],
        "hidden_denied_count": 0,
    }


@pytest.mark.django_db
def test_assert_can_names_create_refused_on_a_folder(acme, support):
    """Unlike on a flow, Create is an action a rule on a folder may hold, so it is named."""
    store(acme, "inbox/")
    inbox = stored(acme, "inbox/")

    with pytest.raises(EntityPermissionDeniedError) as refusal:
        resolver_of(support, acme).assert_can(FILE, [inbox.id], CREATE, not_found=NotFound())

    assert refusal.value.extra_response_data["denied_entities"] == [
        {"entity_type": "file", "id": inbox.id, "name": "inbox", "action": "create"}
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("entity_id", "queries"),
    [(2**63 - 1, 2), (2**63, 0)],
    ids=["largest-key", "one-past-it"],
)
def test_assert_can_asks_the_database_only_for_ids_a_file_key_can_hold(
    acme, support, entity_id, queries, django_assert_num_queries
):
    resolver = resolver_of(support, acme)
    not_found = NotFound()

    with django_assert_num_queries(queries), pytest.raises(NotFound) as error:
        resolver.assert_can(FILE, [entity_id], READ, not_found=not_found)

    assert error.value is not_found


# ---- paths as storage holds them ----


@pytest.mark.django_db
def test_path_written_from_the_root_is_refused(acme, support):
    """`/finance/a.csv` is no stored path; answering for it would skip the rule on `finance/`."""
    store(acme, "finance/a.csv")
    file_rule(support, acme, "finance/", 0)
    resolver = resolver_of(support, acme)

    with pytest.raises(ValueError, match="/finance/a.csv"):
        resolver.file_mask_for_path("/finance/a.csv")
    with pytest.raises(ValueError, match="/finance"):
        resolver.all_inside_have("/finance/", READ)


# ---- queries ----


@pytest.mark.django_db
def test_masks_for_100_paths_use_one_query(acme, support, django_assert_num_queries):
    store(acme, *[f"finance/{number:03d}.csv" for number in range(50)])
    file_rule(support, acme, "finance/", READ | UPDATE)
    file_rule(support, acme, "finance/007.csv", 0)
    paths = [f"finance/{number:03d}.csv" for number in range(100)]
    resolver = resolver_of(support, acme)

    with django_assert_num_queries(1) as captured:
        masks = resolver.file_masks_for_paths(paths)

    assert RULES_TABLE in captured.captured_queries[0]["sql"]
    assert masks == {path: 6 for path in paths} | {"finance/007.csv": 0}


@pytest.mark.django_db
def test_rules_are_read_once_for_a_resolver(acme, support, django_assert_num_queries):
    store(acme, "vault/shown.csv", "finance/a.csv")
    file_rule(support, acme, "vault/", 0)
    file_rule(support, acme, "vault/shown.csv", READ)
    resolver = resolver_of(support, acme)

    with django_assert_num_queries(1):
        assert resolver.pass_through_folder_paths("") == {"vault/"}
    with django_assert_num_queries(0):
        assert resolver.file_mask_for_path("vault/other.csv") == 0
        assert resolver.file_masks_for_paths(["finance/a.csv", "vault/shown.csv"]) == {
            "finance/a.csv": 2,
            "vault/shown.csv": 2,
        }
        assert resolver.pass_through_folder_paths("vault/") == set()
    with django_assert_num_queries(1) as captured:
        assert resolver.all_inside_have("vault/", READ) == (True, 0)
    assert RULES_TABLE not in captured.captured_queries[0]["sql"]


@pytest.mark.django_db
def test_all_inside_have_counts_in_one_query_after_the_rules(
    acme, support, django_assert_num_queries
):
    store(acme, *[f"reports/{number:03d}.csv" for number in range(30)])
    file_rule(support, acme, "reports/", READ | DELETE)
    file_rule(support, acme, "reports/007.csv", READ)
    resolver = resolver_of(support, acme)

    # A resolver that has not read the role's rules yet reads them first.
    with django_assert_num_queries(2):
        assert resolver.all_inside_have("reports/", DELETE) == (False, 1)
    with django_assert_num_queries(1):
        assert resolver.all_inside_have("reports/", EXPORT) == (False, 30)


@pytest.mark.django_db
def test_accessible_files_are_filtered_inside_the_database(
    acme, support, django_assert_num_queries
):
    store(acme, *[f"vault/{number:02d}.csv" for number in range(20)], "finance/a.csv")
    file_rule(support, acme, "vault/", 0)
    file_rule(support, acme, "finance/", READ | UPDATE)
    resolver = resolver_of(support, acme)

    # The role's rules, then the rows: never a query per file.
    with django_assert_num_queries(2):
        editable = list(resolver.accessible(FILE, UPDATE).order_by("path"))

    assert [(row.path, row.entity_permissions_mask) for row in editable] == [
        ("finance/", 6),
        ("finance/a.csv", 6),
    ]


# ---- principals without per-item rules ----


PRINCIPALS_WITHOUT_RULES = {
    "superadmin": lambda built_in_role: EffectivePermissions(is_superadmin=True, role=None),
    "built-in-role": lambda built_in_role: EffectivePermissions(
        is_superadmin=False, role=built_in_role, by_resource={"files": int(READ | UPDATE)}
    ),
    # A plugin's service account or the system API key.
    "no-role": lambda built_in_role: EffectivePermissions(
        is_superadmin=False, role=None, by_resource={"files": int(READ | CREATE | USE)}
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("principal", "expected_mask", "everything_is_deletable"),
    [("superadmin", 31, (True, 0)), ("built-in-role", 6, (False, 2)), ("no-role", 3, (False, 2))],
)
def test_superadmin_and_built_in_role_touch_no_rule_table(
    acme, role_member, principal, expected_mask, everything_is_deletable, django_assert_num_queries
):
    store(acme, "finance/a.csv")
    # Never written for a built-in role; here to show such a row would not be read.
    file_rule(role_member, acme, "finance/", 0)
    resolver = EntityPermissionResolver(PRINCIPALS_WITHOUT_RULES[principal](role_member), acme.id)

    with django_assert_num_queries(0):
        masks = resolver.file_masks_for_paths(["finance/a.csv", "finance/", "new/upload.csv"])
        pass_through = resolver.pass_through_folder_paths("")
    with django_assert_num_queries(2) as captured:
        masks_of_stored_rows = masks_of_rows(resolver, "finance/a.csv", "finance/")
        deletable = resolver.all_inside_have("", DELETE)

    assert masks == dict.fromkeys(["finance/a.csv", "finance/", "new/upload.csv"], expected_mask)
    assert masks_of_stored_rows == dict.fromkeys(["finance/a.csv", "finance/"], expected_mask)
    assert pass_through == set()
    assert deletable == everything_is_deletable
    assert all(RULES_TABLE not in query["sql"] for query in captured.captured_queries)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("files_default", "expected"), [(READ, 2), (READ | CREATE | UPDATE, 7)]
)
def test_custom_role_without_rules_resolves_like_a_built_in_role(
    acme, role_member, files_default, expected
):
    """With no rule to apply, the Default Actions reach every file and folder unchanged."""
    store(acme, "finance/a.csv")
    custom = resolver_of(make_role(acme, "Support", files_default), acme)
    built_in = EntityPermissionResolver(
        EffectivePermissions(
            is_superadmin=False, role=role_member, by_resource={"files": int(files_default)}
        ),
        acme.id,
    )
    paths = ["finance/", "finance/a.csv"]

    for resolver in (custom, built_in):
        assert masks_of_rows(resolver, *paths) == dict.fromkeys(paths, expected)
        assert resolver.file_masks_for_paths(paths) == dict.fromkeys(paths, expected)
