from rbac.identity.passwords.failure_description import describe_failure


def test_never_includes_the_exception_message():
    """The message may carry an email or a raw token; only the location is logged."""
    try:
        raise ValueError("victim@example.com RAW_TOKEN_MARKER")
    except ValueError as error:
        description = describe_failure(error)

    assert "victim@example.com" not in description
    assert "RAW_TOKEN_MARKER" not in description
