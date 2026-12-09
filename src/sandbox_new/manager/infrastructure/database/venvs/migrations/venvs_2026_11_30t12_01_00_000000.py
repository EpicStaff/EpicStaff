import re

from piccolo.apps.migrations.auto.migration_manager import MigrationManager

ID = "2026-11-30T12:01:00:000000"
VERSION = "1.36.0"
DESCRIPTION = (
    "Give every stored venv and wheel failure its code, and drop the stored texts a "
    "user must not read"
)

# Separate from the migration that adds error_code: Piccolo runs raw steps before
# column changes, so a raw step cannot see a column added in the same migration.

# Frozen copies, as they were when this was written, of the codes and of the texts the
# uv failures carry. A migration never imports the domain: the domain moves on, this
# file must not. Those texts name nothing but the user's own input -- a package name, a
# version specification, their own source's build output -- so a row holding one keeps
# it. Every other stored text was an exception's own words, which can name ids, paths
# and internals: the row keeps only the generic code.
_SERVER_ERROR_CODE = "server_error"
_PACKAGE = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_USER_TEXTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"Package '{_PACKAGE}' does not exist\."), "package_not_found"),
    (
        re.compile(rf"Package '{_PACKAGE}' has no version matching '[<>=!~][^'\s]*'\."),
        "package_version_not_found",
    ),
    (
        re.compile(
            rf"Package '{_PACKAGE}' requires versions of its dependencies that conflict "
            r"with the other requested packages\."
        ),
        "dependency_conflict",
    ),
    # The generic build failure's text from this release on. No row holds it yet; listed
    # so a row written after this release keeps its text going backwards and forwards.
    (re.compile(r"The environment couldn't be built\."), "build_failed"),
    (re.compile(r"Could not build a wheel from this source(?:\.|: .+)", re.DOTALL), "build_failed"),
    (re.compile(r"This wheel has no source archive to build\."), "build_failed"),
    (re.compile(r"The build produced \d+ wheels, expected exactly one\."), "build_failed"),
    # Written by the 2026-11-19 migration on a venv whose libraries it refused. It names
    # only the user's own library strings and says what to change, so it stays; no domain
    # error ever wrote it, and the venv cannot be built as it is, hence `build_failed`.
    (
        re.compile(
            r"Removed libraries an earlier release accepted and this one refuses: .+\. "
            r"Declare them again as a package name, with the version in the specification\."
        ),
        "build_failed",
    ),
]
# Failures the user caused that earlier releases stored in the error's own words, which
# name ids and library names. The row gets the code and drops the text: a client then
# reads the fixed text for the code, as for the same failure today, never "server error".
_CODED_TEXTS: list[tuple[re.Pattern[str], str]] = [
    # The generic build failure's earlier text, which told the user to check their
    # libraries even when the cause was the server's: the client reads the fixed text.
    (
        re.compile(
            r"Could not build the environment\. Check the library names and version "
            r"specifications\."
        ),
        "build_failed",
    ),
    (
        re.compile(r"CustomLibrary\(name='.+'\) already exists\.", re.DOTALL),
        "custom_library_name_taken",
    ),
    (
        re.compile(r"Custom library '.+' is not stored here\.", re.DOTALL),
        "custom_library_name_not_found",
    ),
    (
        re.compile(r"Custom library '.+' has no built version yet\. .+", re.DOTALL),
        "custom_library_not_published",
    ),
    (
        re.compile(
            r"CustomLibrary\(id=\d+\) is '.+', but this is a distribution named '.+'\.",
            re.DOTALL,
        ),
        "wheel_name_mismatch",
    ),
    (
        re.compile(r"CustomLibrary\(id=\d+\) already has version '.+'\. .+", re.DOTALL),
        "wheel_version_taken",
    ),
]


async def forwards():
    manager = MigrationManager(migration_id=ID, app_name="venvs", description=DESCRIPTION)

    async def code_stored_failures():
        """Rewrite every row holding an error text into a code and, maybe, the text.

        Runs over both tables in the same way: a venv build and a wheel build store
        their failures alike. Not reversed: going backwards drops `error_code` with the
        previous migration, and the texts dropped here are gone for good -- they live
        on only in the logs of the builds that wrote them. So are the codes of rows
        that keep no text: after going backwards and forwards again such a row reads
        as `server_error`, even when the user caused the failure.
        """
        from manager.infrastructure.database.venvs.tables import VenvTable

        for table in ("venv", "wheel"):
            rows = await VenvTable.raw(
                f"SELECT id, error FROM {table} WHERE error IS NOT NULL"
            ).run()
            for row in rows:
                code, text = _code_stored_failure(row["error"])
                await VenvTable.raw(
                    f"UPDATE {table} SET error_code = {{}}, error = {{}} WHERE id = {{}}",
                    code,
                    text,
                    row["id"],
                ).run()
            # A failed row with no text still failed: without a code a GET would show
            # no failure at all. Also covers going backwards and forwards again, after
            # the rows above lost their texts.
            await VenvTable.raw(
                f"UPDATE {table} SET error_code = {{}} "
                "WHERE status = 'failed' AND error_code IS NULL",
                _SERVER_ERROR_CODE,
            ).run()

    manager.add_raw(code_stored_failures)

    return manager


def _code_stored_failure(error: str) -> tuple[str, str | None]:
    """The code a stored error text stands for, and the text the row may keep.

    Matched by the whole text, never a part of it: a text that only contains a uv
    sentence could carry anything else around it.
    """
    for pattern, code in _USER_TEXTS:
        if pattern.fullmatch(error):
            return code, error
    for pattern, code in _CODED_TEXTS:
        if pattern.fullmatch(error):
            return code, None
    return _SERVER_ERROR_CODE, None
