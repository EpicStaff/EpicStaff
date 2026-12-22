"""Fail when a third-party container image is not pinned by version and digest.

Run from the repo root: ``python3 .github/scripts/check_image_pins.py`` (CI: the
``check-image-pins`` job of ``.github/workflows/pr.yml``). A reference passes when it is
``<name>:<tag>@sha256:<64 lowercase hex digits>`` with a tag other than ``latest``, or is
``scratch``, an earlier stage of the same Dockerfile (by name; by index only for ``--from``
and mount ``from=``), a first-party ``ghcr.io/epicstaff/`` image (the release pins those,
``pin_image_digests.py``) or, as a YAML ``image:`` value, an entry of ``LOCALLY_BUILT_IMAGES``
or a first-party image under the registry variable ``${IMAGE_REGISTRY:?}/``. A YAML ``image:``
value under ``${THIRD_PARTY_IMAGE_REGISTRY:?}/`` is checked without that prefix: the rest must be
pinned. Any other reference containing ``$`` fails: variables are not resolved, so write the
pinned reference literally.

Scanned: tracked files outside the top-level ``docs/`` and ``libraries/``. Dockerfiles
(``Dockerfile``, ``Containerfile``, either plus ``.<suffix>``, ``*.Dockerfile``,
``*.Containerfile``, any case), after joining lines that end in ``\\``: every ``FROM``,
``COPY``/``ADD --from=``, ``RUN --mount=...,from=``, the same after ``ONBUILD``, and a
``# syntax=`` or ``// syntax=`` among the leading parser directives and ``//`` lines (after a
``#!`` first line, which Docker drops). YAML files: every ``image:`` key, every
``uses: docker://`` and, in workflows, a ``container:`` scalar.

Reported as "cannot be verified", never skipped: a ``FROM``, ``--from`` or ``--mount`` this
script cannot read, a Dockerfile line holding a control character, no-break space, non-ASCII
whitespace or undecodable byte (Python and BuildKit split it differently), a leading
``--`` flag of a ``FROM``, ``COPY``, ``ADD`` or ``RUN`` holding a quote, backslash or non-ASCII
character (BuildKit unquotes a flag and reads it byte by byte), a ``RUN``, ``COPY`` or ``ADD``
with a heredoc name holding a backslash (Docker matches the terminator line raw, this script
joins it to the next line), a ``# escape=`` directive (not emulated; reported on line 1), and a
YAML value that is not a one-line scalar (block scalar, alias, tag, empty, flow-style mapping).
Known false alarms, failing closed: a YAML ``image`` key that is not an image (a workflow
input, an action's ``image: Dockerfile``), an ``"image"`` key in JSON inside a workflow
``run:`` block, and a heredoc body line that looks like a checked instruction.
Not scanned: shell scripts (``docker run`` / ``docker pull``), workflow ``run:`` blocks,
Python, Markdown, ``docker buildx bake`` files, compose ``build.dockerfile_inline`` and
``docker-image://`` build contexts (``additional_contexts``, ``build.context``), and a
``BUILDKIT_SYNTAX`` build argument.

This checks that a reference is pinned, not that its publisher is trusted: review decides that.
"""

import itertools
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[2]

FIRST_PARTY_PREFIX = "ghcr.io/epicstaff/"
# The registries src/docker-compose.yaml pulls from, as it writes them: an operator points them at
# a registry of their own (src/env.yaml). Only the prefix is a variable, so the pin stays checkable.
FIRST_PARTY_REGISTRY_PREFIX = "${IMAGE_REGISTRY:?}/"
THIRD_PARTY_REGISTRY_PREFIX = "${THIRD_PARTY_IMAGE_REGISTRY:?}/"

# Exact YAML `image:` values that name either an image a lab builds itself or one a lab copies
# from a file this check already covers. Matched as written; not applied to Dockerfiles.
LOCALLY_BUILT_IMAGES = {
    # Built from es_plugins/lab/Dockerfile by the same compose entry (build: next to image:).
    "es-plugins-lab-helper:${ES_PLUGINS_LAB_RUN:?}",
    # The es_plugins service it extends builds it from src/es_plugins/Dockerfile.
    "es-plugins-lab-node:${ES_PLUGINS_LAB_RUN:?}",
    # Built from plugins_egress/lab/Dockerfile by the same compose entry.
    "${EGRESS_LAB_NAME:?}-tools:local",
    # The plugins_egress service it extends builds it from src/plugins_egress/Dockerfile.
    "${EGRESS_LAB_NAME:?}-proxy:local",
    # run.sh copies the epicstaff-nginx image from src/docker-compose.yaml, checked here.
    "${DEVELOPMENT_LAB_NGINX_IMAGE:?}",
}

# Top-level directories only: a nested docs/ or libraries/ directory is scanned.
EXCLUDED_DIRECTORIES = ("docs/", "libraries/")
DOCKERFILE_NAME_RE = re.compile(
    r"^(?:(?:dockerfile|containerfile)(?:\..+)?|.+\.(?:dockerfile|containerfile))$", re.IGNORECASE
)
DOCKERIGNORE_NAME_RE = re.compile(r"\.dockerignore$", re.IGNORECASE)
YAML_FILE_RE = re.compile(r"\.ya?ml$", re.IGNORECASE)
WORKFLOW_FILE_RE = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$", re.IGNORECASE)

# `# <name>=<value>` lines at the top of a Dockerfile. Unlike Docker, an unknown name does not
# end them: a newer BuildKit may know it, and would then still pull a `# syntax=` below it.
PARSER_DIRECTIVE_RE = re.compile(r"^\s*#\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*=\s*(?P<value>.*?)\s*$")
# The other form BuildKit reads a syntax reference from, when no `# syntax=` is set.
SLASH_SYNTAX_RE = re.compile(r"^\s*//\s*syntax\s*=\s*(?P<value>.*?)\s*$", re.IGNORECASE)
CONTINUATION_RE = re.compile(r"\\[ \t]*$")
# A heredoc word whose name holds a backslash: Docker compares the terminator line raw, while
# this script reads a terminator ending in `\` as a continuation and joins the next line to it.
HEREDOC_BACKSLASH_RE = re.compile(r"(?:^|\s)\d*<<-?\S*\\")
# Invisible characters, and whitespace Python splits on but BuildKit's byte-wise flag scanner
# does not: C0 controls but tab, DEL, C1 controls, no-break space, U+FFFD (an undecodable byte)
# and any whitespace other than space and tab.
DOCKERFILE_CONTROL_RE = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\xa0\\ufffd]|[^\\S \\t]")
# BuildKit unquotes a flag and reads flags byte by byte, so it may split one inside a non-ASCII
# character.
UNREADABLE_FLAG_RE = re.compile("[\"'\\\\]|[^\\x00-\\x7f]")
YAML_LINE_BREAK_RE = re.compile("\\r\\n|[\\n\\r\\x85\\u2028\\u2029]")

YAML_KEY_RE = re.compile(
    r"""^\s*(?:-\s+)*(?P<quote>["']?)(?P<key>image|container|uses)(?P=quote)\s*:(?P<value>.*)$"""
)
# A key inside a flow mapping: `{ image: x }`, `{a: 1, "image" : x}`.
YAML_FLOW_KEY_RE = re.compile(r"""[{,\[]\s*["']?(?P<key>image|container|uses)["']?\s*:""")
YAML_MAPPING_KEY_RE = re.compile(r"""^\s*["']?[\w.-]+["']?\s*:(?:\s|$)""")
YAML_EXPRESSION_RE = re.compile(r"\$\{\{.*?\}\}|\$\{[^{}]*\}")
YAML_COMMENT_RE = re.compile(r"(?:^|\s+)#.*$")
YAML_ANCHOR_RE = re.compile(r"^&\S+(?:\s+|$)")
YAML_UNREADABLE_VALUE_START = ("{", "[", "|", ">", "*", "!", "?", "%", "@", "`")
DOCKER_SCHEME = "docker://"

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
NOT_ONE_REFERENCE_RE = re.compile(r"""[\s{}\[\],"']""")
CANNOT_VERIFY = "cannot be verified"


def is_dockerfile(path: str) -> bool:
    name = PurePosixPath(path).name
    return bool(DOCKERFILE_NAME_RE.match(name)) and not DOCKERIGNORE_NAME_RE.search(name)


def read_lines(path: Path, is_yaml: bool) -> list[str]:
    """The lines of a file, split where its own parser splits them.

    Docker ends a line on a line feed only; YAML also on a carriage return, next line
    (U+0085) and the line and paragraph separators. ``str.splitlines`` breaks on more than
    either (form feed, for one), so a ``FROM`` after ``\\<form feed>`` would be joined to
    the line above here and built as a stage by Docker.
    """
    # utf-8-sig: a byte order mark would hide an instruction or key on the first line.
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    if is_yaml:
        return YAML_LINE_BREAK_RE.split(text)
    return [line.removesuffix("\r") for line in text.split("\n")]


def tracked_files() -> dict[str, list[str]]:
    """The lines of every scanned file git tracks under REPO_ROOT."""
    root = REPO_ROOT
    # -z: paths come unquoted, so a name with non-ASCII characters is not silently dropped.
    command = ["git", "ls-files", "-z"]
    output = subprocess.run(command, cwd=root, check=True, capture_output=True, encoding="utf-8")
    return {
        path: read_lines(root / path, is_yaml=not is_dockerfile(path))
        for path in output.stdout.split("\0")
        if path
        and not path.startswith(EXCLUDED_DIRECTORIES)
        and (is_dockerfile(path) or YAML_FILE_RE.search(path))
        and (root / path).is_file()
    }


def pin_problem(reference: str) -> str | None:
    """Return why a reference is not pinned, or None when it is."""
    if "$" in reference:
        return f"a variable, so the pin {CANNOT_VERIFY}: write the pinned reference literally"
    if not reference or NOT_ONE_REFERENCE_RE.search(reference):
        return f"not one image reference, so the pin {CANNOT_VERIFY}"
    name_and_tag, separator, digest = reference.partition("@")
    if not separator:
        return "no @sha256 digest"
    if not DIGEST_RE.match(digest):
        return "the digest is not sha256:<64 lowercase hex digits>"
    last_slash, last_colon = name_and_tag.rfind("/"), name_and_tag.rfind(":")
    if last_colon <= last_slash:
        return "no tag next to the digest: write <image>:<version>@sha256:<digest>"
    tag = name_and_tag[last_colon + 1 :]
    if not TAG_RE.match(tag):
        return f"tag {tag!r} is not a valid image tag"
    return "the tag is latest, which names no version" if tag == "latest" else None


def check_reference(
    path: str, number: int, written: str, stages: Sequence[str] = (), allow_index: bool = False
) -> list[str]:
    """The violation for a reference as written; an earlier Dockerfile stage in `stages` passes.

    A stage index passes only with `allow_index` (``--from`` and mount ``from=``): BuildKit
    resolves a ``FROM`` by stage name only.
    """
    if written.lower() in stages:
        return []
    if allow_index and re.fullmatch(r"[0-9]+", written) and int(written) < len(stages):
        return []
    if written.startswith(FIRST_PARTY_PREFIX):
        return []
    problem = pin_problem(written)
    return [] if problem is None else [f"{path}:{number}: {written}: {problem}"]


def unverifiable(path: str, number: int, written: str, reason: str) -> list[str]:
    return [f"{path}:{number}: {written.strip()}: {CANNOT_VERIFY}: {reason}"]


def dockerfile_instructions(lines: list[str], start: int) -> list[tuple[int, str]]:
    """Each instruction from line index `start` on as (first line number, joined text).

    Lines ending in ``\\`` are joined to the next one; comment and blank lines inside such an
    instruction are dropped, as Docker does.
    """

    instructions: list[tuple[int, str]] = []
    parts: list[str] = []
    for number, line in enumerate(lines[start:], start=start + 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not parts:
            first_number = number
        continuation = CONTINUATION_RE.search(line)
        parts.append(line[: continuation.start()] if continuation else line)
        if not continuation:
            instructions.append((first_number, "".join(parts)))
            parts = []
    if parts:
        instructions.append((first_number, "".join(parts)))
    return instructions


def split_keyword(text: str) -> tuple[str, str]:
    """The instruction keyword, upper-cased, and the rest of the instruction."""
    parts = text.split(None, 1)
    return (parts[0].upper(), parts[1] if len(parts) == 2 else "") if parts else ("", "")


def from_sources(keyword: str, words: list[str]) -> list[str | None]:
    """The ``--from=`` values of a COPY / ADD or the mount ``from=`` values of a RUN.

    None stands for a flag this script cannot read into one value.
    """
    sources: list[str | None] = []
    for position, word in enumerate(words):
        flag, separator, value = word.partition("=")
        if keyword != "RUN" and flag.lower() == "--from":
            sources.append(value or None)
        elif keyword == "RUN" and flag.lower() == "--mount":
            if not separator:
                # Only a flag before the command is BuildKit's; a later one is the command's.
                if all(earlier.startswith("--") for earlier in words[:position]):
                    sources.append(None)
                continue
            for key, _, source in (field.partition("=") for field in value.split(",")):
                if key.strip().lower() == "from":
                    sources.append(source or None)
    return sources


def has_unreadable_flag(words: list[str]) -> bool:
    """Whether a leading ``--`` word, which BuildKit reads as a flag, holds a quote, a
    backslash or a non-ASCII character."""
    flags = itertools.takewhile(lambda word: word.startswith("--"), words)
    return any(UNREADABLE_FLAG_RE.search(flag) for flag in flags)


def check_dockerfile(path: str, lines: list[str]) -> list[str]:
    violations: list[str] = []
    for number, line in enumerate(lines, start=1):
        if DOCKERFILE_CONTROL_RE.search(line):
            reason = "a control character, non-ASCII whitespace or undecodable byte"
            violations += unverifiable(path, number, ascii(line), reason)
    # Docker drops a `#!` first line before reading directives. Any `//` line, not only a
    # `// <name>=<value>` one, keeps the scan going, so a `// syntax=` below it is still checked.
    directives_start = 1 if lines and lines[0].lstrip().startswith("#!") else 0
    directives_end, has_escape_directive = directives_start, False
    for index in range(directives_start, len(lines)):
        line = lines[index]
        directive = PARSER_DIRECTIVE_RE.match(line)
        if directive is None and not line.lstrip().startswith("//"):
            break
        directives_end = index + 1
        directive = directive or SLASH_SYNTAX_RE.match(line)
        name = directive.groupdict().get("name", "syntax").lower() if directive else ""
        if name == "syntax":
            violations += check_reference(path, index + 1, directive.group("value"))
        has_escape_directive = has_escape_directive or name == "escape"
    if has_escape_directive:
        return unverifiable(path, 1, lines[0], "escape directive") + violations
    stages: list[str] = []  # lower-cased; "" for an unnamed stage, so indices stay right
    for number, text in dockerfile_instructions(lines, directives_end):
        keyword, arguments = split_keyword(text)
        if keyword == "ONBUILD":
            keyword, arguments = split_keyword(arguments)
        words = arguments.split()
        if keyword in ("COPY", "ADD", "RUN") and HEREDOC_BACKSLASH_RE.search(arguments):
            reason = "a heredoc name with a backslash"
            violations += unverifiable(path, number, text, reason)
            continue  # the lines glued to its terminator are not read
        if keyword in ("FROM", "COPY", "ADD", "RUN") and has_unreadable_flag(words):
            reason = (
                f"a {keyword} flag with a quote, backslash or non-ASCII character: "
                "write the flag without quotes or backslashes"
            )
            violations += unverifiable(path, number, text, reason)
            if keyword != "FROM":
                continue  # its --from and --mount values are not read; FROM still adds a stage
        if keyword == "FROM":
            while words and words[0].startswith("--"):
                words.pop(0)
            is_named = len(words) == 3 and words[1].upper() == "AS"
            if len(words) == 1 or is_named:
                if words[0].lower() != "scratch":
                    violations += check_reference(path, number, words[0], stages)
            else:
                violations += unverifiable(path, number, text, "a FROM this script cannot read")
            stages.append(words[2].lower() if is_named else "")
        elif keyword in ("COPY", "ADD", "RUN"):
            for source in from_sources(keyword, words):
                if source is None:
                    reason = f"a {keyword} --from or --mount this script cannot read"
                    violations += unverifiable(path, number, text, reason)
                else:
                    violations += check_reference(path, number, source, stages, allow_index=True)
    return violations


def yaml_value(value: str) -> str | None:
    """The plain scalar after a key, without comment, anchor or quotes.

    Returns "" when nothing follows the key, None when the value is not a one-line scalar.
    """
    value = YAML_ANCHOR_RE.sub("", YAML_COMMENT_RE.sub("", value).strip())
    if value.startswith(YAML_UNREADABLE_VALUE_START):
        return None
    if value[:1] in ("'", '"'):
        return value[1:-1] if len(value) >= 2 and value[-1] == value[0] else None
    return value


def check_yaml_line(
    path: str, number: int, line: str, next_line: str, is_workflow: bool
) -> list[str]:
    """The violations on one YAML line; `next_line` is the next non-blank, non-comment line."""
    match = YAML_KEY_RE.match(line)
    key = match.group("key") if match else ""
    value = yaml_value(match.group("value")) if match else None
    if key == "uses":
        if value is not None and value.startswith(DOCKER_SCHEME):
            return check_reference(path, number, value.removeprefix(DOCKER_SCHEME))
        if value is None and DOCKER_SCHEME in line:
            return unverifiable(path, number, line, "the docker:// value is not a one-line scalar")
    elif key == "image" or (key == "container" and is_workflow):
        if value is None:
            reason = f"the {key} value is not a plain one-line scalar: write it on the {key} line"
            return unverifiable(path, number, line, reason)
        if key == "image" and (
            value in LOCALLY_BUILT_IMAGES or value.startswith(FIRST_PARTY_REGISTRY_PREFIX)
        ):
            return []
        if key == "image":
            value = value.removeprefix(THIRD_PARTY_REGISTRY_PREFIX)
        if value:
            return check_reference(path, number, value.removeprefix(DOCKER_SCHEME))
        # A workflow container mapping: its image key is on a later line and checked there.
        is_indented = len(next_line) - len(next_line.lstrip()) > len(line) - len(line.lstrip())
        if key == "container" and is_indented and YAML_MAPPING_KEY_RE.match(next_line):
            return []
        return unverifiable(path, number, line, f"the {key} value is not on the {key} line")

    for flow_key in YAML_FLOW_KEY_RE.finditer(YAML_EXPRESSION_RE.sub("", line)):
        name = flow_key.group("key")
        is_docker_action = name == "uses" and DOCKER_SCHEME in line
        if name == "image" or (name == "container" and is_workflow) or is_docker_action:
            return unverifiable(path, number, line, f"a flow-style {name} key, use block style")
    return []


def check_yaml(path: str, lines: list[str]) -> list[str]:
    is_workflow = bool(WORKFLOW_FILE_RE.match(path))
    meaningful = [
        (number, line)
        for number, line in enumerate(lines, start=1)
        if line.strip() and not line.lstrip().startswith("#")
    ]
    violations = []
    for position, (number, line) in enumerate(meaningful):
        next_line = meaningful[position + 1][1] if position + 1 < len(meaningful) else ""
        violations += check_yaml_line(path, number, line, next_line, is_workflow)
    return violations


def main() -> int:
    """Check every scanned file tracked under REPO_ROOT; 1 on a violation."""
    violations = []
    for path, lines in sorted(tracked_files().items()):
        violations += (check_dockerfile if is_dockerfile(path) else check_yaml)(path, lines)
    if not violations:
        print("Image pins: OK")
        return 0
    print("ERROR: third-party image not pinned by version and digest")
    for violation in violations:
        print(f"  {violation}")
    print(
        "  -> Write <image>:<version>@sha256:<digest>, the multi-arch index digest from\n"
        "     `docker buildx imagetools inspect <image>:<version>`. An image a lab builds\n"
        "     itself goes in LOCALLY_BUILT_IMAGES in .github/scripts/check_image_pins.py, "
        "with why.\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
