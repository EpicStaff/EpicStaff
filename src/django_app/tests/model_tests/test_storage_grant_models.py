"""The node storage flags and flow attachments are gone; the temporary account table's rules."""

import os
import re
from pathlib import Path

import pytest
from django.db import IntegrityError, transaction

from storage_credentials.models import TemporaryStorageAccount
from tables.models import Graph, Session

DJANGO_APP = Path(__file__).resolve().parents[2]
# What machine file access lists replaced. Migrations keep reading them by name.
_REMOVED_NAMES = re.compile(
    r"GraphStorageFile|StorageGrantFields|storage_grant_(read|write|delete)|services\.storage_grants"
)
_SKIPPED_DIRECTORIES = {"tests", "migrations", "__pycache__", "node_modules", ".git"}


def _python_files(root: Path):
    """Every Python module under `root`, namespace packages included. Virtual environments
    (recognised by their `pyvenv.cfg`) are never entered."""
    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in _SKIPPED_DIRECTORIES and not Path(directory, name, "pyvenv.cfg").exists()
        ]
        yield from (Path(directory, name) for name in names if name.endswith(".py"))


def test_no_code_references_the_removed_names():
    found = [
        f"{path.relative_to(DJANGO_APP.parent).as_posix()}:{number}"
        for root in (DJANGO_APP, DJANGO_APP.parent / "shared")
        for path in _python_files(root)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if _REMOVED_NAMES.search(line)
    ]

    assert not found, found
    assert not (DJANGO_APP / "tables" / "services" / "storage_grants").exists()


@pytest.mark.django_db
def test_a_session_may_hold_several_temporary_accounts(default_org):
    graph = Graph.objects.create(name="many-accounts", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)

    TemporaryStorageAccount.objects.create(session=session, access_key="first", shared_actions=["read"])
    TemporaryStorageAccount.objects.create(session=session, access_key="second", shared_actions=[])

    assert TemporaryStorageAccount.objects.filter(session=session).count() == 2


@pytest.mark.django_db
def test_an_account_still_has_exactly_one_owner(default_org):
    with pytest.raises(IntegrityError), transaction.atomic():
        TemporaryStorageAccount.objects.create(access_key="ownerless")

