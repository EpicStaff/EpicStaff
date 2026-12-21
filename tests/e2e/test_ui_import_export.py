"""Browser journey: export a flow from its card, import the downloaded file from the flow list.

Export runs as a job and the browser downloads the zip when it is done. Import opens the
browser's file picker (the page creates the file input on the fly), may show a review of the
flow's Python code first, then a result dialog. Importing into the same organization creates
a copy named "<name> #2", which is what the journey looks for.
"""

import io
import zipfile
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import create_python_flow
from helpers.polling import poll

pytestmark = pytest.mark.ui

# The export job is polled every 2 s; the download starts after it completes.
EXPORT_DOWNLOAD_TIMEOUT_MILLISECONDS = 60_000
IMPORT_TIMEOUT_SECONDS = 60


def flow_card(page: Page, flow_name: str) -> Locator:
    return page.locator("app-flow-card").filter(has=page.get_by_text(flow_name, exact=True))


def test_flow_is_exported_and_imported_back_as_a_copy(
    editor_page: Page, user_client: ApiClient, tmp_path: Path
) -> None:
    page = editor_page
    name = f"e2e-ui-export-{unique_suffix()}"
    create_python_flow(user_client, name)

    page.goto("/flows")
    flow_card(page, name).get_by_test_id("flow-card-menu-button").click()
    page.get_by_test_id("flow-card-menu-export").locator("button").click()
    export_dialog = page.get_by_test_id("confirm-dialog")
    with page.expect_download(timeout=EXPORT_DOWNLOAD_TIMEOUT_MILLISECONDS) as download_info:
        export_dialog.get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    archive_path = tmp_path / download_info.value.suggested_filename
    download_info.value.save_as(archive_path)
    with zipfile.ZipFile(io.BytesIO(archive_path.read_bytes())) as archive:
        assert name in archive.read("export.json").decode()

    with page.expect_file_chooser() as chooser_info:
        page.get_by_test_id("flows-import-button").click()
    chooser_info.value.set_files(archive_path)
    # A flow with Python code is shown for review before it is imported.
    review_import = page.get_by_test_id("import-review-import-button").locator("button")
    result_dialog = page.get_by_test_id("import-result-dialog")
    expect(review_import.or_(result_dialog)).to_be_visible()
    if review_import.is_visible():
        review_import.click()
    expect(result_dialog).to_be_visible()
    result_dialog.get_by_test_id("import-result-close-button").click()

    copy_name = f"{name} #2"
    poll(
        lambda: page_results(user_client.get("/api/graphs/", params={"limit": 1000}).json()),
        lambda flows: any(flow["name"] == copy_name for flow in flows),
        timeout=IMPORT_TIMEOUT_SECONDS,
        describe=f"the imported copy {copy_name} to exist",
    )
    expect(flow_card(page, copy_name)).to_be_visible()
