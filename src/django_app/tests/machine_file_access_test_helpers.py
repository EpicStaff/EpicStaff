"""Reading a storage policy the way storage enforces it, for machine file access tests."""

from fnmatch import fnmatchcase

LIST = "s3:ListBucket"


def policy_allows(policy: dict, action: str, key: str, *, bucket: str = "bucket") -> bool:
    """Whether storage lets the account do `action` on `key`: an Allow applies and no Deny does.

    For ListBucket `key` is the listed prefix, matched against the `s3:prefix` conditions.
    """

    def applies(statement: dict) -> bool:
        if action not in statement["Action"]:
            return False
        if action == LIST:
            condition = statement["Condition"]
            return any(
                fnmatchcase(key, pattern) for pattern in condition["StringLike"]["s3:prefix"]
            ) and not any(
                fnmatchcase(key, pattern)
                for pattern in condition.get("StringNotLike", {}).get("s3:prefix", [])
            )
        return any(
            fnmatchcase(f"arn:aws:s3:::{bucket}/{key}", resource)
            for resource in statement["Resource"]
        )

    statements = policy["Statement"]
    return any(s["Effect"] == "Allow" and applies(s) for s in statements) and not any(
        s["Effect"] == "Deny" and applies(s) for s in statements
    )
