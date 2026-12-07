from collections.abc import Sequence

from rbac.access.entity_permissions._wording import _action_label
from rbac.access.entity_permissions.errors import (
    DeniedEntity,
    EntityPermissionDeniedError,
    _DenialWording,
)
from storage_credentials.exceptions import TemporaryPolicyTooLargeError


class MachineFileAccessTooLargeError(TemporaryPolicyTooLargeError):
    """A file access list, or the credential combining several, is over the storage backend's size limit.

    Raised when a list is saved, and when a run starts whose credential combines lists
    that each fit.
    """

    default_detail = "Too many single files — grant their folder instead"


class _CeilingWording:
    """Says which file actions a machine may not be given, and why, in readable sentences.

    A file or folder the saver lacks an action on is told the way every refusal tells
    it; a folder whose contents lack an action is told as such, since the saver may hold
    the action on the folder itself; what lies inside is only counted.
    """

    def __init__(
        self,
        denied: Sequence[DeniedEntity],
        denied_inside: Sequence[DeniedEntity],
        hidden_denied_count: int,
        more_denied_count: int = 0,
    ):
        self._denied = denied
        self._denied_inside = denied_inside
        self._hidden_denied_count = hidden_denied_count
        self._more_denied_count = more_denied_count

    def text(self) -> str:
        sentences = [_DenialWording(self._denied, 0, self._more_denied_count).text()]
        action_codes_by_folder: dict[str, list[str]] = {}
        for folder in self._denied_inside:
            action_codes_by_folder.setdefault(folder.name, []).append(folder.action)
        sentences.extend(
            self._sentence_about_inside(name, action_codes)
            for name, action_codes in action_codes_by_folder.items()
        )
        if self._hidden_denied_count:
            named = [*self._denied, *self._denied_inside]
            sentences.append(
                _DenialWording(named, self._hidden_denied_count)._sentence_about_hidden_items()
            )
        return " ".join(sentence for sentence in sentences if sentence)

    @staticmethod
    def _sentence_about_inside(folder_name: str, action_codes: list[str]) -> str:
        labels = ", ".join(_action_label(code) for code in action_codes)
        return (
            f'You can\'t give a machine {labels.lower()} on the folder "{folder_name}": '
            f"your role lacks {labels} on something inside it."
        )


class MachineFileAccessDeniedError(EntityPermissionDeniedError):
    """A save would hand a machine a file action the saver does not hold (403).

    The body is every refusal's: `denied_entities` names the files and folders the saver
    can view (a folder also when something inside it lacks the action), and
    `hidden_denied_count` counts the others, the items inside such a folder included.

    Args:
        denied: The files and folders the saver lacks an action on.
        denied_inside: The folders the saver holds an action on that something inside
            them lacks, with that action.
    """

    def __init__(
        self,
        *,
        denied: list[DeniedEntity],
        denied_inside: list[DeniedEntity] | None = None,
        hidden_denied_count: int = 0,
        more_denied_count: int = 0,
    ):
        # Kept as given, before the named limit, so refusals of several machines can be
        # told as one. The response carries the counts the limit leaves
        # (`extra_response_data`), which may be larger.
        self.denied = list(denied)
        self.denied_inside = list(denied_inside or ())
        self.given_hidden_denied_count = hidden_denied_count
        self.given_more_denied_count = more_denied_count
        super().__init__(
            denied=[*self.denied, *self.denied_inside],
            hidden_denied_count=hidden_denied_count,
            more_denied_count=more_denied_count,
        )

    def _wording(
        self, denied: Sequence[DeniedEntity], hidden_denied_count: int, more_denied_count: int
    ) -> str:
        # `denied` is what the named limit kept of both lists.
        named = set(denied)
        return _CeilingWording(
            [entity for entity in self.denied if entity in named],
            [entity for entity in self.denied_inside if entity in named],
            hidden_denied_count,
            more_denied_count,
        ).text()


class _AttachedSurfacesCopyDeniedError(MachineFileAccessDeniedError):
    """A copy refused because surfaces it attaches anew give file access the copier lacks (403).

    The body names the files as every ceiling refusal does; the message names the surfaces.

    Args:
        refusal: The ceiling's refusal of the refused surfaces' rows judged together, so
            a file reached through two of them is named or counted once.
    """

    def __init__(self, *, surface_names: list[str], refusal: MachineFileAccessDeniedError):
        self._surface_names = surface_names
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            hidden_denied_count=refusal.given_hidden_denied_count,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self, denied: Sequence[DeniedEntity], hidden_denied_count: int, more_denied_count: int
    ) -> str:
        names = [f'"{name}"' for name in self._surface_names]
        if len(names) == 1:
            return f"Can't copy: the surface {names[0]} gives file access you don't hold."
        listed = f"{', '.join(names[:-1])} and {names[-1]}"
        return f"Can't copy: the surfaces {listed} give file access you don't hold."


class _RunsWithFileAccessDeniedError(MachineFileAccessDeniedError):
    """A change refused because the code it changes runs with file access the saver lacks (403).

    The body names the files as every ceiling refusal does; the message says what may not
    be changed and names nothing the saver cannot view (spec 8.2).

    Args:
        refusal: The ceiling's refusal of every row the code runs with.
        message: The whole message.
    """

    def __init__(self, *, refusal: MachineFileAccessDeniedError, message: str):
        self._message = message
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            hidden_denied_count=refusal.given_hidden_denied_count,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self, denied: Sequence[DeniedEntity], hidden_denied_count: int, more_denied_count: int
    ) -> str:
        return self._message
