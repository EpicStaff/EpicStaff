"""What the terminal UI finds in a plugin folder by itself: the built app in `spa/dist` only for a
plugin with an app, and the newest SDK wheel only for a backend whose lock does not pin the SDK
yet (`pack --local-wheel` is refused for a pinned one)."""

import json

import pytest

from epicstaff_plugin.requirements_lock import lock_line
from epicstaff_plugin.tui.detect import detected_values, plugin_folder

SDK_DIGEST = "0" * 64


def _wheel(directory, version):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"epicstaff_plugin-{version}-py3-none-any.whl"
    path.write_bytes(b"wheel")
    return path


@pytest.mark.parametrize(
    ("build_app", "expected"),
    [(True, "spa/dist"), (False, None)],
    ids=["built", "not-built"],
)
def test_the_built_app_is_found_in_spa_dist(plugin_source, build_app, expected):
    source, spa = plugin_source
    if build_app:
        (source / "spa").mkdir()
        spa.rename(source / "spa" / "dist")

    found = detected_values(plugin_folder(source), source)["spa_dir"]

    assert found == (str(source.resolve() / expected) if expected else None)


def test_a_plugin_without_an_app_needs_no_built_app(weather_source):
    manifest_path = weather_source / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    del manifest["spa"]
    manifest_path.write_text(json.dumps(manifest))
    (weather_source / "spa" / "dist").mkdir(parents=True)
    (weather_source / "spa" / "dist" / "index.html").write_text("<!doctype html>")

    found = detected_values(plugin_folder(weather_source), weather_source)

    assert found["has_spa"] is False and found["spa_dir"] is None


def test_the_newest_sdk_wheel_is_found_for_a_backend_whose_lock_does_not_pin_the_sdk(weather_source, tmp_path):
    _wheel(weather_source.parent / "dist", "0.1.0")
    newest = _wheel(tmp_path / "dist", "0.2.0")
    (tmp_path / "dist" / "other-9.0.0-py3-none-any.whl").write_bytes(b"wheel")

    found = detected_values(plugin_folder(weather_source), tmp_path)

    assert found["needs_local_wheel"] is True
    assert found["local_wheel"] == str(newest.resolve())


def test_no_sdk_wheel_is_offered_when_the_lock_pins_the_sdk(weather_source, tmp_path):
    lock = weather_source / "backend" / "requirements.lock"
    lock.write_text(lock.read_text() + lock_line("epicstaff-plugin", "0.1.0", SDK_DIGEST) + "\n")
    _wheel(tmp_path / "dist", "0.2.0")

    found = detected_values(plugin_folder(weather_source), tmp_path)

    assert found["needs_local_wheel"] is False and found["local_wheel"] is None
