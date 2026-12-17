from tables.import_export.version_conversions.base import VersionConverter


@VersionConverter.register(from_version=7)
def v7_to_v8(data: dict) -> dict:
    """
    v7 -> v8:
    - A venv library carries `is_custom`, and an export carries the custom libraries
      its venvs install as `CustomLibrary` entries with their wheels. A version 7 file
      has neither, so nothing in it changes. The version moves only so that a version
      7 reader, which would drop `is_custom` and resolve the name against a package
      index, refuses a file that carries a custom library.
    """
    return data
