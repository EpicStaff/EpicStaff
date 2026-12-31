"""An in-memory stand-in for the sandbox's venv and custom-library API.

The sandbox is an external service, so django_app tests replace only its clients
(`VenvService.client_class`, `CustomLibraryService.client_class`): `patched_sandbox()`
answers their calls from this stand-in.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models import Organization

#: The stand-in of the running test, for helpers that get no fixture (`make_venv`).
active: "FakeSandbox | None" = None


class FakeSandbox:
    """The sandbox's venvs and custom libraries, keyed by the id the sandbox gives them."""

    def __init__(self):
        self.venvs: dict[str, dict] = {}
        self.libraries: dict[str, dict] = {}
        self.removed: list[str] = []
        self.remove_error: Exception | None = None
        self.update_error: Exception | None = None
        self.updates: list[tuple[str, dict]] = []
        self.venv_client = None
        self.library_client = None

    def add_venv(
        self,
        org: Organization,
        name: str,
        *,
        libs: list[dict] | None = None,
        status: str = "completed",
    ) -> SandboxVenvBinding:
        upstream_id = str(9000 + len(self.venvs))
        self.venvs[upstream_id] = {
            "id": int(upstream_id),
            "name": name,
            "libs": libs or [],
            "scope": str(org.id),
            "status": status,
        }
        return SandboxVenvBinding.objects.create(org_id=org.id, resource_id=upstream_id)

    def add_library(self, org: Organization, name: str) -> SandboxCustomLibraryBinding:
        upstream_id = str(7000 + len(self.libraries))
        self.libraries[upstream_id] = {"id": int(upstream_id), "name": name}
        return SandboxCustomLibraryBinding.objects.create(org_id=org.id, resource_id=upstream_id)

    def list_venvs(self, *, ids, search=None, order=None, limit=None, offset=None):
        ids = [str(venv_id) for venv_id in ids]
        result = [
            dict(venv)
            for venv_id, venv in self.venvs.items()
            if venv_id in ids and (search is None or search.lower() in venv["name"].lower())
        ]
        return {"count": len(result), "result": result}

    def list_libraries(self, *, ids, limit=None, offset=None):
        ids = [str(library_id) for library_id in ids]
        result = [dict(library) for library_id, library in self.libraries.items() if library_id in ids]
        return {"count": len(result), "result": result}

    def update_venv(self, venv_id, payload):
        if self.update_error is not None:
            raise self.update_error
        self.updates.append((venv_id, payload))
        self.venvs[venv_id].update(payload)
        return dict(self.venvs[venv_id])

    def stop_venv_build(self, venv_id):
        venv = self.venvs[venv_id]
        if venv.get("status") in ("declared", "waiting"):
            venv["status"] = "stopped"
        return dict(venv)

    def remove_venv(self, venv_id):
        if self.remove_error is not None:
            raise self.remove_error
        self.removed.append(venv_id)
        self.venvs.pop(venv_id, None)

    def remove_library(self, library_id):
        self.removed.append(library_id)
        self.libraries.pop(library_id, None)


@contextmanager
def patched_sandbox() -> Iterator[FakeSandbox]:
    """Answer every venv and custom-library sandbox call from a fresh FakeSandbox."""
    global active
    fake = FakeSandbox()
    with (
        patch("proxies.sandbox.services.VenvService.client_class") as venv_client_class,
        patch("proxies.sandbox.services.CustomLibraryService.client_class") as library_client_class,
    ):
        venv_client = venv_client_class.return_value.__enter__.return_value
        venv_client.list.side_effect = fake.list_venvs
        venv_client.retrieve.side_effect = lambda venv_id: dict(fake.venvs[venv_id])
        venv_client.update.side_effect = fake.update_venv
        venv_client.remove.side_effect = fake.remove_venv
        venv_client.stop_build.side_effect = fake.stop_venv_build
        library_client = library_client_class.return_value.__enter__.return_value
        library_client.list.side_effect = fake.list_libraries
        library_client.retrieve.side_effect = lambda library_id: dict(fake.libraries[library_id])
        library_client.remove.side_effect = fake.remove_library
        fake.venv_client = venv_client
        fake.library_client = library_client
        active = fake
        try:
            yield fake
        finally:
            active = None
