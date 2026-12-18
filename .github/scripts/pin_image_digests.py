#!/usr/bin/env python3
"""Pin EpicStaff-built service images in a docker-compose.yaml to their built digests.

Reads a `{service: digest}` JSON map (as produced by the build-and-push workflow's
digest aggregation job) and rewrites each matching service's `image:` field from a
tag-based reference (e.g. `${IMAGE_REGISTRY:?}/<svc>:${IMAGE_TAG:?}`) to a
digest-pinned reference (`${IMAGE_REGISTRY:?}/<svc>@sha256:<digest>`). The registry
variable is kept, so an operator can still pull the pinned images from a registry of
their own.

Services not present in the digest map (e.g. third-party images such as redis,
nginx, postgres) are left completely untouched.

Usage: pin_image_digests.py <digest_map.json> <source_compose.yaml> <dest_compose.yaml>
"""

from __future__ import annotations

import json
import re
import sys

from ruamel.yaml import YAML

# Matches `${IMAGE_REGISTRY:?}/<service>:<anything>` or `${IMAGE_REGISTRY:?}/<service>@<anything>`,
# capturing the registry/service prefix so the tag/digest suffix can be swapped out
# regardless of its exact current form.
IMAGE_PREFIX_RE = re.compile(r"^(\$\{IMAGE_REGISTRY:\?\}/(?P<service>[^:@]+))[:@].*$")


def main() -> int:
    if len(sys.argv) != 4:
        print(
            "usage: pin_image_digests.py <digest_map.json> <source_compose.yaml> <dest_compose.yaml>",
            file=sys.stderr,
        )
        return 2

    digest_map_path, src, dst = sys.argv[1], sys.argv[2], sys.argv[3]

    with open(digest_map_path, encoding="utf-8") as f:
        digest_map: dict[str, str] = json.load(f)

    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 4096

    with open(src, encoding="utf-8") as f:
        data = yaml.load(f)

    services = (data.get("services") or {}) if isinstance(data, dict) else {}

    pinned = 0
    for svc in services.values():
        if not isinstance(svc, dict):
            continue

        image = svc.get("image")
        if not isinstance(image, str):
            continue

        match = IMAGE_PREFIX_RE.match(image)
        if not match:
            continue

        service_name = match.group("service")
        digest = digest_map.get(service_name)
        if not digest:
            continue

        svc["image"] = f"{match.group(1)}@{digest}"
        pinned += 1

    unpinned = [
        name
        for name, svc in services.items()
        if isinstance(svc, dict)
        and isinstance(svc.get("image"), str)
        and "${IMAGE_TAG" in svc["image"]
    ]
    if unpinned:
        print(
            "error: the following services still reference ${IMAGE_TAG} after "
            f"pinning (missing digest-map.json entry?): {', '.join(sorted(unpinned))}",
            file=sys.stderr,
        )
        return 1

    with open(dst, "w", encoding="utf-8") as f:
        yaml.dump(data, f)

    print(f"wrote {dst} (pinned {pinned} of {len(services)} services to digests)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
