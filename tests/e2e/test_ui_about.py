"""Browser journey for the About dialog: it shows the build the backend reports.

The Help menu's "About EpicStaff" row opens the dialog. Its build label, branch, backend commit, import/export
format and feature switches come from `GET /api/system-info/`, so the journey reads that endpoint and compares.
The label rules (a release shows its version, a branch build its short commit, otherwise `local`) are the
frontend's `shortBuildLabel`.
"""

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient

pytestmark = pytest.mark.ui

SHORT_SHA_LENGTH = 7
UNKNOWN = "unknown"
FEATURE_LABELS = {
    "chats": "Chats",
    "plugins": "Plugins",
    "session_audit": "Session audit",
    "user_audit": "User audit",
}


def expected_build_label(info: dict) -> str:
    if info["version"]:
        return info["version"]
    if info["git_ref"] and info["git_sha"]:
        return info["git_sha"][:SHORT_SHA_LENGTH]
    return "local"


def test_about_dialog_shows_the_backend_build(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    info = user_client.get("/api/system-info/").json()

    page.get_by_test_id("sidenav-help-button").click()
    # The About row appears once the app has loaded the build.
    page.get_by_test_id("help-menu-about-button").click()

    dialog = page.get_by_test_id("about-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_test_id("about-dialog-build-label")).to_have_text(expected_build_label(info))
    expect(dialog.get_by_test_id("about-dialog-branch")).to_have_text(info["git_ref"] or UNKNOWN)
    backend_commit = dialog.get_by_test_id("about-dialog-backend-commit")
    expect(backend_commit).to_contain_text(info["git_sha"][:SHORT_SHA_LENGTH] if info["git_sha"] else UNKNOWN)
    expect(dialog.get_by_test_id("about-dialog-import-version")).to_have_text(str(info["import_version"]))

    features = dialog.get_by_test_id("about-dialog-feature")
    expect(features).to_have_count(len(FEATURE_LABELS))
    for key, label in FEATURE_LABELS.items():
        row = features.filter(has_text=label)
        expect(row.get_by_test_id("about-dialog-feature-state")).to_have_text("On" if info["features"][key] else "Off")

    dialog.get_by_test_id("about-dialog-close-button").locator("button").click()
    expect(dialog).to_have_count(0)
