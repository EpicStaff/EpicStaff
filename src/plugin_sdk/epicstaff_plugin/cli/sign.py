"""`epicstaff-plugin sign`: add or replace the signature of a built package."""

from pathlib import Path

from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import EXIT_INVALID, EXIT_OK, UsageError, print_problems
from epicstaff_plugin.package_layout import read_package_file
from epicstaff_plugin.package_writer import write_signed_copy
from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.signing import sign_package


def sign(package_path: Path, key_path: Path) -> int:
    if not package_path.is_file():
        raise UsageError(f"{package_path} is not a file")
    secret_key = read_secret_key(key_path)
    try:
        package = read_package_file(package_path, ignore_signature=True)
    except PackageProblemsError as error:
        print_problems(error.problems)
        return EXIT_INVALID
    manifest = package.manifest
    signature = sign_package(package.contents, manifest.id, manifest.version, secret_key)
    write_signed_copy(package_path, package, signature, package_path)
    print(f"signed {package_path} with key {secret_key.public_key.display_id}")
    return EXIT_OK
