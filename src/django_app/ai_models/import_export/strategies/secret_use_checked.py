from import_export.strategies.base import EntityImportExportStrategy
from rest_framework.exceptions import ValidationError
from tables.services.secrets import SecretUseDeniedError
from tables.services.secrets.exceptions import ModelEndpointNotSettableError
from tables.services.secrets.secret_use_checks import SecretUseCheck
from tables.services.secrets.secret_use_service import SecretActor


class SecretUseCheckedStrategy(EntityImportExportStrategy):
    """A strategy whose `create_entity` gates what it stores like an API write."""

    # The API write path's Secret Use check of this entity type, run on every entity the
    # import creates; None for a type whose import carries no secret and no endpoint.
    secret_use_check: SecretUseCheck | None = None

    def _check_secret_use(self, data: dict, actor: SecretActor | None) -> None:
        if self.secret_use_check is None:
            return
        # Import has no request to read the actor from. Without a user there is no
        # one to hold secrets:USE, so an entity with markers is denied. Each entity is a
        # write of its own: the first entity refused for lacking Use ends the import,
        # naming its secrets only.
        try:
            # Import always creates the entity, so every marker and endpoint in it is new.
            self.secret_use_check(actor, None, data)
        except (SecretUseDeniedError, ModelEndpointNotSettableError) as denial:
            # Raised as a validation error, like every other rejection in this
            # strategy, so a caller handling the strategy's errors sees one kind.
            # It leaves the import's transaction, rolling it back.
            raise ValidationError(denial.field_errors()) from denial
