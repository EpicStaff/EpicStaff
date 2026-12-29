"""Find the secrets a config's `epicstaff_secret(<name>)` markers name and its organization lacks."""

from tables.models import Secret
from tables.services.secrets.secret_resolver import extract_secret_marker_names


class MissingSecretLookup:
    """Tell which marker names are no secret of an organization.

    One instance per request or per serializer: it reads an organization's secret names once,
    when the first marker is met, so a list of configs costs one query and one without
    markers costs none.
    """

    def __init__(self) -> None:
        self._names_by_org: dict[int, frozenset[str]] = {}

    def messages(self, values: object, org_id: int) -> dict[str, list[str]]:
        """Return a message per missing secret under the key of `values` whose marker names it.

        Another organization's secret, or one in the recycle bin, is missing: a run would not
        find it either. Values that are no object hold no markers.
        """
        if not isinstance(values, dict):
            return {}
        messages = {}
        for key, value in values.items():
            names = extract_secret_marker_names({key: value})
            missing = names - self._secret_names(org_id) if names else set()
            if missing:
                messages[key] = [f"No secret named '{name}'." for name in sorted(missing)]
        return messages

    def _secret_names(self, org_id: int) -> frozenset[str]:
        if org_id not in self._names_by_org:
            # The secret resolver's lookup: the org's own, non-binned secrets by name.
            # Nothing is decrypted, so a value that cannot be decrypted is a run-time error.
            self._names_by_org[org_id] = frozenset(
                Secret.objects.filter(org_id=org_id).values_list("name", flat=True)
            )
        return self._names_by_org[org_id]
