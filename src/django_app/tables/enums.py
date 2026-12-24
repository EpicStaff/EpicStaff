from enum import Enum, unique


@unique
class SessionWarningType(Enum):
    USER_VARS_WITH_NO_USER = (
        "Because no user was provided, default flow variables were used instead of persistent ones."
    )
    # Shown followed by the reason.
    AGENT_TOOLS_WITHOUT_STORAGE = (
        "The Python tools of this flow's agents have no access to file storage in this run."
    )
