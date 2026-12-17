# Vision Tool (OpenAI Vision)
#
# `openai_api_key` is NOT a function parameter: args_schema.json declares it
# with "input_type": "user_input", so it is set in the tool configuration and
# the sandbox injects it as a module-level global -- the agent never sees it.
import base64
from pathlib import PurePosixPath
from urllib.parse import urlparse

from openai import OpenAI
from epicstaff_common import require_setting, safe_error_message


MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
MAX_STORED_IMAGE_BYTES = 20 * 1024 * 1024


def image_source(image_path_url: str) -> str:
    """Return what OpenAI loads the image from: the URL as given, or a stored image as a data URL."""
    url = urlparse(image_path_url)
    if url.scheme in ("http", "https") and url.netloc:
        return image_path_url
    if url.scheme:
        raise ValueError(f"'{image_path_url}' is not an http(s) URL or a storage path")

    media_type = MEDIA_TYPES.get(PurePosixPath(image_path_url).suffix.lower())
    if media_type is None:
        raise ValueError(
            f"'{image_path_url}' is not an http(s) URL or a storage path of a "
            f"{', '.join(MEDIA_TYPES)} file"
        )

    from epicstaff_storage import EpicStaffStorage

    storage = EpicStaffStorage()
    if storage.info(image_path_url)["size"] > MAX_STORED_IMAGE_BYTES:
        raise ValueError(
            f"'{image_path_url}' is larger than {MAX_STORED_IMAGE_BYTES // (1024 * 1024)} MB"
        )
    image = base64.b64encode(storage.read_bytes(image_path_url)).decode()
    return f"data:{media_type};base64,{image}"


def main(
    image_path_url: str,
    model: str = "gpt-4o-mini",
    question: str = "What's in this image?",
    **kwargs,
) -> str:
    """
    Analyze an image using OpenAI Vision API.

    Args:
        image_path_url: Public http(s) URL or storage path of the image
        model: OpenAI model identifier (default: gpt-4o-mini)
        question: What to ask about the image

    Returns:
        str: Description of the image or error message
    """
    try:
        image_data = image_source(image_path_url)
    except (ValueError, FileNotFoundError, PermissionError, RuntimeError) as error:
        return f"An error occurred: {error}"
    except OSError:
        return "An error occurred: this run has no access to file storage."

    try:
        client = OpenAI(api_key=require_setting(globals(), "openai_api_key"))
        response = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question},
                        {"type": "image_url", "image_url": {"url": image_data}},
                    ],
                }
            ],
        )

        return response.choices[0].message.content

    except Exception as error:
        return f"An error occurred: {safe_error_message(error)}"
