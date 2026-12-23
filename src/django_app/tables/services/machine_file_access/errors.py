from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from rbac.access.entity_permissions._wording import _action_label, _action_labels
from rbac.access.entity_permissions.errors import (
    DeniedEntity,
    EntityPermissionDeniedError,
    _DenialWording,
)
from storage_credentials.exceptions import TemporaryPolicyTooLargeError
from tables.services.machine_file_access.file_access_entries import _FOLDER, entry_path


class MachineFileAccessTooLargeError(TemporaryPolicyTooLargeError):
    """A set of file access rows, or the credential combining several, is over the storage backend's size limit.

    Raised when the rows are saved (a surface's storage items, a flow's Flow files, a node's
    picks), and when a run starts whose credential combines sets that each fit.
    """

    default_detail = "Too many single files — grant their folder instead"


class _CeilingWording:
    """Says which file actions a machine may not be given, and why, in readable sentences.

    A file or folder the saver lacks an action on is told the way every refusal tells
    it; a folder whose contents lack an action is told as such, since the saver may hold
    the action on the folder itself; what lies inside is never named.
    """

    def __init__(
        self,
        denied: Sequence[DeniedEntity],
        denied_inside: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int = 0,
    ):
        self._denied = denied
        self._denied_inside = denied_inside
        self._has_hidden_denied_entities = has_hidden_denied_entities
        self._more_denied_count = more_denied_count

    def text(self) -> str:
        sentences = [_DenialWording(self._denied, False, self._more_denied_count).text()]
        action_codes_by_folder: dict[str, list[str]] = {}
        for folder in self._denied_inside:
            action_codes_by_folder.setdefault(folder.name, []).append(folder.action)
        sentences.extend(
            self._sentence_about_inside(name, action_codes)
            for name, action_codes in action_codes_by_folder.items()
        )
        if self._has_hidden_denied_entities:
            named = [*self._denied, *self._denied_inside]
            sentences.append(_DenialWording(named, True)._sentence_about_hidden_items())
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

    The `context` is every refusal's: `denied_entities` names the files and folders the saver
    can view (a folder also when something inside it lacks the action), and
    `has_hidden_denied_entities` says whether there are others, the items inside such a
    folder included, never how many.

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
        has_hidden_denied_entities: bool = False,
        more_denied_count: int = 0,
    ):
        # Kept as given, before the named limit, so refusals of several machines can be
        # told as one. The response carries what the limit leaves (in its `context`):
        # a larger `more_denied_count`, and hidden items it left out.
        self.denied = list(denied)
        self.denied_inside = list(denied_inside or ())
        self.given_has_hidden_denied_entities = has_hidden_denied_entities
        self.given_more_denied_count = more_denied_count
        super().__init__(
            denied=[*self.denied, *self.denied_inside],
            has_hidden_denied_entities=has_hidden_denied_entities,
            more_denied_count=more_denied_count,
        )

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        # `denied` is what the named limit kept of both lists.
        named = set(denied)
        return _CeilingWording(
            [entity for entity in self.denied if entity in named],
            [entity for entity in self.denied_inside if entity in named],
            has_hidden_denied_entities,
            more_denied_count,
        ).text()


class _AttachedSurfacesCopyDeniedError(MachineFileAccessDeniedError):
    """A copy refused because surfaces it attaches anew give file access the copier lacks (403).

    The body names the files as every ceiling refusal does; the message names the surfaces.

    Args:
        refusal: The ceiling's refusal of the refused surfaces' rows judged together, so
            a file reached through two of them is told once.
    """

    def __init__(self, *, surface_names: list[str], refusal: MachineFileAccessDeniedError):
        self._surface_names = surface_names
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            has_hidden_denied_entities=refusal.given_has_hidden_denied_entities,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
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
            has_hidden_denied_entities=refusal.given_has_hidden_denied_entities,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        return self._message


# The flow's whole list of Flow files in the payload of its save; left out, the rows stay
# as they are.
FLOW_FILES_KEY = "storage_file_permissions"


class RefusedFileActionOpening(Enum):
    """How the sentence telling one refused action on a file or folder opens: what the save does with it.

    `TICKED` allows an action on a row of the flow's Flow files; `ROW_REMOVED` removes the
    row of an item, which then takes the actions of the folder row above it;
    `GIVEN_THROUGH_SURFACES` is an action an agent or task node newly gets in its flow,
    where its surfaces and the flow's rows both allow it; `HAD_BY_THE_LOCKED_NODE` is an
    action a node has now, which locks it for a saver who lacks it (`NodeFileAccessLock`).
    """

    TICKED = 'You can\'t give this flow {action} on the {item_type} "{path}"'
    ROW_REMOVED = 'You can\'t remove the {item_type} "{path}" from this flow'
    GIVEN_THROUGH_SURFACES = (
        'You can\'t give this node {action} on the {item_type} "{path}" through its surfaces'
    )
    HAD_BY_THE_LOCKED_NODE = 'This node has {action} on the {item_type} "{path}"'


@dataclass(frozen=True)
class RefusedFileAction:
    """One action on a file or folder a save is refused, on a file the saver can view.

    Attributes:
        path: The file or folder, as `StorageFile.path` holds it.
        action_name: The action, as people read it (`_FileAccessFlag.action_name`).
        opening: What the save does with the action: how its sentence opens.
        missing: The actions the saver lacks for it, as a bit mask.
        missing_inside: They are lacking on something inside the folder, not on the folder itself.
    """

    path: str
    item_type: str
    action_name: str
    opening: RefusedFileActionOpening
    missing: int
    missing_inside: bool


class _RefusedFileActionsWording:
    """Says which actions on files and folders a save is refused, and what the saver lacks.

    One sentence per refused action, naming the action that is missing; a removed row is
    told once for each place something is lacking. Nothing inside a folder is named.
    """

    def __init__(self, refused_actions: Sequence[RefusedFileAction]):
        self._refused_actions = refused_actions

    def text(self) -> str:
        missing_by_sentence: dict[tuple[str, str], int] = {}
        for refused in self._refused_actions:
            opening = refused.opening.value.format(
                action=refused.action_name.capitalize(),
                item_type=refused.item_type,
                path=entry_path(refused.path, refused.item_type),
            )
            place = "something inside it" if refused.missing_inside else "it"
            missing_by_sentence[opening, place] = (
                missing_by_sentence.get((opening, place), 0) | refused.missing
            )
        return " ".join(
            f"{opening}: your role lacks {_listed(_action_labels(missing))} on {place}."
            for (opening, place), missing in missing_by_sentence.items()
        )


def _listed(words: Sequence[str]) -> str:
    """The words as a sentence lists them: "Create, Edit and Delete"."""
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


class FlowFilesChangeDeniedError(MachineFileAccessDeniedError):
    """A save refused because it changes actions of the flow's Flow files the saver does not hold (403).

    The body names the files as every ceiling refusal does; the message says which
    actions of which rows may not be changed. The error's `attr` is the key of the save
    that carries the Flow files (`FLOW_FILES_KEY`), so a client can show the refusal
    where they are edited.

    Args:
        refusal: The ceiling's refusal of every changed action.
        refused_actions: The refused actions of rows the saver can view.
    """

    def __init__(
        self,
        *,
        refusal: MachineFileAccessDeniedError,
        refused_actions: Sequence[RefusedFileAction],
    ):
        self._message = _RefusedFileActionsWording(refused_actions).text()
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            has_hidden_denied_entities=refusal.given_has_hidden_denied_entities,
            more_denied_count=refusal.given_more_denied_count,
        )
        # The exception handler reads a detail keyed by a field as that field's error.
        self.detail = {FLOW_FILES_KEY: self.detail}

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        return self._message


class NodeSurfacesDeniedError(MachineFileAccessDeniedError):
    """A save refused because an agent or task node would newly get file actions in its flow the saver does not hold (403).

    The body names the files as every ceiling refusal does; the message says which
    actions on which files the node may not be given, one sentence per action.

    Args:
        refusal: The ceiling's refusal of every action the node newly gets in its flow.
        refused_actions: The refused actions on files the saver can view.
    """

    def __init__(
        self,
        *,
        refusal: MachineFileAccessDeniedError,
        refused_actions: Sequence[RefusedFileAction],
    ):
        self._message = _RefusedFileActionsWording(refused_actions).text()
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            has_hidden_denied_entities=refusal.given_has_hidden_denied_entities,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        # No refused action on a file the saver can view: told as every ceiling refusal tells it.
        return self._message or super()._wording(
            denied, has_hidden_denied_entities, more_denied_count
        )


NODE_LOCKED_MESSAGE = (
    "You can't change this node: it uses files your role doesn't have full access to."
)


class NodeLockedError(MachineFileAccessDeniedError):
    """A save refused because it changes a node that has file actions the saver does not hold (403).

    The body names the files as every ceiling refusal does; the message is
    `NODE_LOCKED_MESSAGE`, then one sentence per action the node has on a file the saver
    can view and lacks. It never tells of the files the saver cannot view.

    Args:
        refusal: The ceiling's refusal of every action the node has.
        refused_actions: The actions the saver lacks, on files they can view.
    """

    def __init__(
        self,
        *,
        refusal: MachineFileAccessDeniedError,
        refused_actions: Sequence[RefusedFileAction],
    ):
        self._message = " ".join(
            filter(None, [NODE_LOCKED_MESSAGE, _RefusedFileActionsWording(refused_actions).text()])
        )
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            has_hidden_denied_entities=refusal.given_has_hidden_denied_entities,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        return self._message


@dataclass(frozen=True)
class RefusedFlowFilePick:
    """One row of Flow files a node may not newly pick, on a file the saver can view.

    Attributes:
        path: The row's file or folder, as `StorageFile.path` holds it.
        action_names: The actions the pick newly gives at or under the row that the saver
            does not hold, as people read them (`_FileAccessFlag.action_name`), in row
            order.
    """

    path: str
    item_type: str
    action_names: tuple[str, ...]


def _refused_pick_sentence(pick: RefusedFlowFilePick) -> str:
    actions = _listed([name.capitalize() for name in pick.action_names])
    # A folder row reaches everything inside it, and nothing inside is named.
    place = "it or on something inside it" if pick.item_type == _FOLDER else "it"
    return (
        f'You can\'t use "{entry_path(pick.path, pick.item_type)}" in this node: '
        f"your role lacks {actions} on {place}."
    )


class FlowFilePickDeniedError(MachineFileAccessDeniedError):
    """A save refused because a node newly picks rows of Flow files whose actions the saver does not hold (403).

    The body names the files as every ceiling refusal does; the message says which rows
    the node may not use and which of their actions the saver lacks.

    Args:
        refusal: The ceiling's refusal of every action the new picks give the node.
        picks: The refused rows of files the saver can view.
    """

    def __init__(
        self, *, refusal: MachineFileAccessDeniedError, picks: Sequence[RefusedFlowFilePick]
    ):
        self._message = " ".join(_refused_pick_sentence(pick) for pick in picks)
        super().__init__(
            denied=refusal.denied,
            denied_inside=refusal.denied_inside,
            has_hidden_denied_entities=refusal.given_has_hidden_denied_entities,
            more_denied_count=refusal.given_more_denied_count,
        )

    def _wording(
        self,
        denied: Sequence[DeniedEntity],
        has_hidden_denied_entities: bool,
        more_denied_count: int,
    ) -> str:
        # No refused row the saver can view: told as every ceiling refusal tells it.
        return self._message or super()._wording(
            denied, has_hidden_denied_entities, more_denied_count
        )
