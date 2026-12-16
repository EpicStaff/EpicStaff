"""Where a venv build gets an organization's own library from, with the real uv.

An organization uploads a library as a wheel; the build gets those wheels as a
wheelhouse. A public package index may hold a package of the same name, and the
organization's copy must win over it: otherwise whoever publishes the name publicly
decides what runs in the organization's sandbox.

The public index is a second local directory in the PEP 503 layout, handed to uv through
`UV_DEFAULT_INDEX` in place of PyPI, so no test reaches the internet. What is asserted
is what ends up locked and installed, not how uv is called.
"""

import html.parser
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import pytest
from packaging.tags import sys_tags
from packaging.utils import InvalidWheelFilename, canonicalize_name

from manager.application.ports.errors import PackageVersionNotFoundError
from manager.infrastructure.providers import UVProvider

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the venv layout and wheel file names need a POSIX system"
)


def make_wheel(
    directory: Path,
    name: str,
    version: str,
    origin: str,
    *,
    tag: str = "py3-none-any",
    requires: tuple[str, ...] = (),
) -> Path:
    """A real, installable wheel whose module says where it came from."""
    directory.mkdir(parents=True, exist_ok=True)
    wheel = directory / f"{name}-{version}-{tag}.whl"
    dist_info = f"{name}-{version}.dist-info"
    metadata = "\n".join(
        ["Metadata-Version: 2.1", f"Name: {name}", f"Version: {version}"]
        + [f"Requires-Dist: {requirement}" for requirement in requires]
    )
    purelib = "true" if tag.endswith("any") else "false"
    wheel_file = f"Wheel-Version: 1.0\nGenerator: tests\nRoot-Is-Purelib: {purelib}\nTag: {tag}\n"
    files = {
        f"{name}/__init__.py": f'ORIGIN = "{origin}"\n',
        f"{dist_info}/METADATA": metadata + "\n",
        f"{dist_info}/WHEEL": wheel_file,
    }
    files[f"{dist_info}/RECORD"] = "".join(
        f"{path},,\n" for path in [*files, f"{dist_info}/RECORD"]
    )
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return wheel


def publish(index_root: Path, *wheels: Path) -> str:
    """Lay the wheels out as a simple package index and return the URI that names it."""
    by_name: dict[str, list[Path]] = {}
    for wheel in wheels:
        by_name.setdefault(canonicalize_name(wheel.name.split("-")[0]), []).append(wheel)
    for name, named_wheels in by_name.items():
        page = index_root / name
        page.mkdir(parents=True, exist_ok=True)
        links = "\n".join(f'<a href="{wheel.as_uri()}">{wheel.name}</a>' for wheel in named_wheels)
        (page / "index.html").write_text(f"<!DOCTYPE html><html><body>\n{links}\n</body></html>\n")
    return index_root.as_uri()


@pytest.fixture
def public_index(tmp_path, monkeypatch) -> Path:
    """The stand-in for PyPI: what uv uses when nothing tells it otherwise."""
    root = tmp_path / "public_index"
    root.mkdir()
    monkeypatch.setenv("UV_DEFAULT_INDEX", root.as_uri())
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv_cache"))
    return root


@pytest.fixture
def wheelhouse(tmp_path) -> Path:
    """The organization's uploaded libraries."""
    path = tmp_path / "org_wheelhouse"
    path.mkdir()
    return path


@pytest.fixture
async def venv_path(tmp_path, public_index) -> Path:
    path = tmp_path / "venv"
    await UVProvider.init_venv(path)
    return path


def installed_origins(venv_path: Path, *modules: str) -> dict[str, str]:
    """What each module of the venv says about the wheel it was installed from."""
    code = "import importlib\n" + "\n".join(
        f"print('{module}=' + importlib.import_module('{module}').ORIGIN)" for module in modules
    )
    output = subprocess.run(
        [str(UVProvider.get_python_binary(venv_path)), "-c", code],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return dict(line.split("=", 1) for line in output.splitlines())


def is_installed(venv_path: Path, module: str) -> bool:
    result = subprocess.run(
        [str(UVProvider.get_python_binary(venv_path)), "-c", f"import {module}"],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def more_specific_tag_than_pure_python() -> str:
    """A tag of this interpreter and platform: uv prefers it to `py3-none-any`."""
    tag = next(tag for tag in sys_tags() if tag.abi == tag.interpreter)
    return f"{tag.interpreter}-{tag.abi}-{tag.platform}"


async def test_a_library_declared_without_a_version_is_the_organizations_not_a_newer_public_one(
    venv_path, wheelhouse, public_index
):
    make_wheel(wheelhouse, "mylib", "1.0.0", "org")
    publish(public_index, make_wheel(public_index.parent / "files", "mylib", "99.0", "public"))

    await UVProvider.apply(venv_path, "mylib", wheelhouse=wheelhouse)

    assert UVProvider.read_resolved_versions(venv_path) == {"mylib": "1.0.0"}
    assert installed_origins(venv_path, "mylib") == {"mylib": "org"}


async def test_an_exact_pin_is_not_beaten_by_a_public_wheel_that_fits_the_platform_better(
    venv_path, wheelhouse, public_index
):
    make_wheel(wheelhouse, "mylib", "1.0.0", "org")
    public_wheel = make_wheel(
        public_index.parent / "files",
        "mylib",
        "1.0.0",
        "public",
        tag=more_specific_tag_than_pure_python(),
    )
    publish(public_index, public_wheel)

    await UVProvider.apply(venv_path, "mylib==1.0.0", wheelhouse=wheelhouse)

    assert installed_origins(venv_path, "mylib") == {"mylib": "org"}


async def test_other_packages_still_come_from_the_public_index(venv_path, wheelhouse, public_index):
    """The organization's wheels take precedence only for the names they hold: what the
    library depends on, and anything else in the venv, is still fetched publicly."""
    make_wheel(wheelhouse, "mylib", "1.0.0", "org", requires=("dependency_lib",))
    files = public_index.parent / "files"
    publish(
        public_index,
        make_wheel(files, "dependency_lib", "2.0.0", "public"),
        make_wheel(files, "ordinary_lib", "3.0.0", "public"),
    )

    await UVProvider.apply(venv_path, "mylib", "ordinary_lib", wheelhouse=wheelhouse)

    assert installed_origins(venv_path, "mylib", "dependency_lib", "ordinary_lib") == {
        "mylib": "org",
        "dependency_lib": "public",
        "ordinary_lib": "public",
    }


async def test_a_range_only_the_public_version_satisfies_is_refused(
    venv_path, wheelhouse, public_index
):
    make_wheel(wheelhouse, "mylib", "1.0.0", "org")
    publish(public_index, make_wheel(public_index.parent / "files", "mylib", "2.0.0", "public"))

    with pytest.raises(PackageVersionNotFoundError):
        await UVProvider.apply(venv_path, "mylib>=2", wheelhouse=wheelhouse)


async def test_a_wheel_whose_name_does_not_parse_stops_the_build_rather_than_being_skipped(
    venv_path, wheelhouse, public_index
):
    """Leaving such a wheel out would let its name be looked up publicly instead."""
    (wheelhouse / "mylib-1.0.0.whl").write_bytes(b"PK")
    publish(public_index, make_wheel(public_index.parent / "files", "mylib", "99.0", "public"))

    with pytest.raises(InvalidWheelFilename):
        await UVProvider.apply(venv_path, "mylib", wheelhouse=wheelhouse)

    assert not is_installed(venv_path, "mylib")


async def test_an_update_check_reports_the_organizations_version(
    venv_path, wheelhouse, public_index
):
    make_wheel(wheelhouse, "mylib", "1.0.0", "org")
    publish(public_index, make_wheel(public_index.parent / "files", "mylib", "99.0", "public"))

    assert await UVProvider.resolve(venv_path, "mylib", wheelhouse=wheelhouse) == {"mylib": "1.0.0"}


class LinkCollector(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.extend(value for name, value in attrs if name == "href" and value)


def index_links_offered(args: tuple[str, ...]) -> list[Path] | None:
    """The local files the package index named in this command offers, or None when the
    command names no index. Read while the command runs: the index is temporary."""
    if "--index" not in args:
        return None
    index_uri = args[args.index("--index") + 1]
    index_root = Path(unquote(urlparse(index_uri).path))
    offered: list[Path] = []
    for page in sorted(index_root.rglob("index.html")):
        collector = LinkCollector()
        collector.feed(page.read_text())
        for link in collector.links:
            target = urljoin(page.as_uri(), link)
            offered.append(Path(unquote(urlparse(target).path)))
    return offered


@pytest.mark.parametrize("command", ["apply", "resolve"])
async def test_an_uploaded_file_name_cannot_add_a_link_to_the_index(
    monkeypatch, tmp_path, wheelhouse, command
):
    """A wheel's file name is the uploader's input and is accepted as long as it parses.
    The index built from the wheelhouse offers exactly the wheels that are in it."""
    hostile = 'acme-1.0-py3-none-any"><a href="https:evil">x.whl'
    (wheelhouse / "acme-1.0-py3-none-any.whl").write_bytes(b"PK")
    (wheelhouse / hostile).write_bytes(b"PK")
    venv = tmp_path / "venv"
    venv.mkdir()
    offered_per_command: list[list[Path] | None] = []

    async def record(*args: str, **kwargs):
        offered_per_command.append(index_links_offered(args))

    monkeypatch.setattr(UVProvider, "run", record)

    if command == "apply":
        await UVProvider.apply(venv, "acme", wheelhouse=wheelhouse)
    else:
        await UVProvider.resolve(venv, "acme", wheelhouse=wheelhouse)

    assert offered_per_command
    for offered in offered_per_command:
        assert offered is not None, "the wheelhouse was not offered as an index"
        assert sorted(path.name for path in offered) == sorted(
            [hostile, "acme-1.0-py3-none-any.whl"]
        )
        assert all(path.parent == wheelhouse for path in offered)
