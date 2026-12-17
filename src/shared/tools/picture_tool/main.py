# Picture Tool
#
# OpenAI's image models return the image itself, never a link to it, so the tool
# saves it to storage and gives the agent the path.
import base64

from epicstaff_common import require_setting, safe_error_message
from openai import OpenAI


def main(prompt: str, storage_path: str = "", model: str = "gpt-image-2.6-sunburst", **kwargs) -> str:
    from epicstaff_storage import EpicStaffStorage, check_storage_permission

    storage_path = (storage_path or "").strip()
    if not storage_path:
        return (
            "No image was generated: storage_path is missing. "
            "If you don't know which folder to store the image in, ask instead of guessing."
        )
    if not storage_path.lower().endswith(".png"):
        return (
            f"No image was generated: storage_path '{storage_path}' does not end in .png. "
            "If it is a folder, add a file name of your own choice to it."
        )

    storage = EpicStaffStorage()
    try:
        api_key = require_setting(globals(), "api_key")
        # Before the paid request: a path that can't be written must not cost an image.
        check_storage_permission("write_bytes", storage_path)
        if storage.exists(storage_path):
            return f"No image was generated: '{storage_path}' already exists. Choose another file name."
    except PermissionError as error:
        return f"No image was generated: {error}"
    except OSError:
        return "No image was generated: this run has no access to file storage."
    except Exception as error:
        return f"Error executing tool: {safe_error_message(error)}"

    try:
        response = OpenAI(api_key=api_key).images.generate(
            model=model, prompt=prompt, output_format="png"
        )
        image = base64.b64decode(response.data[0].b64_json)
    except Exception as error:
        return f"Failed to generate image: {safe_error_message(error)}"

    try:
        storage.write_bytes(storage_path, image)
    except Exception as error:
        return f"The image was generated but could not be saved: {safe_error_message(error)}"
    return f"Image saved: {storage_path}"
