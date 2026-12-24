"""A built-in tool that touches files in a run without storage tells the agent why it can't.

The storage library words the reason; the tools must pass it on as it is, and not replace
it with a text of their own or fail with a traceback.
"""

import pytest

from conftest import load_tool_main
from epicstaff_storage import EpicStaffStorage, StoragePermissionError


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("s3_file_info_tool", {"file_path": "images/cube.png"}),
        ("picture_tool", {"prompt": "a red cube", "storage_path": "images/cube.png"}),
        ("crewai_vision_tool", {"image_path_url": "images/cube.png"}),
    ],
)
def test_the_storage_librarys_reason_reaches_the_agent(monkeypatch, tool_name, arguments):
    if tool_name != "s3_file_info_tool":
        pytest.importorskip("openai", reason="the tool imports it at module level")
    for name in ("ENDPOINT", "ACCESS_KEY", "SECRET_KEY", "BUCKET_NAME"):
        monkeypatch.delenv(f"STORAGE_{name}", raising=False)
    with pytest.raises(StoragePermissionError) as refusal:
        EpicStaffStorage().info("images/cube.png")
    tool = load_tool_main(tool_name)
    tool.api_key = tool.openai_api_key = "sk-from-config"

    result = tool.main(**arguments)

    assert str(refusal.value) in result
