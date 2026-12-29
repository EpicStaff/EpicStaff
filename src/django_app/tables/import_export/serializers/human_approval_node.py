from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail, ValidationError

from tables.models import ApprovalResponseType, Graph, HumanApprovalNode
from tables.serializers.utils.list_fields import StrippedStringListField
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin
from tables.validators.human_approval_node_validator import HumanApprovalNodeValidator

APPROVER_MEMBER_EMAILS_FIELD = "approver_member_emails"


def approver_member_emails_of(node_entry: dict) -> list[str]:
    """Return the approver emails of an exported Human node entry; none when missing or null.

    Raises:
        ValidationError (400, code `invalid`, on `approver_member_emails`): the value is
            not a list of strings.
    """
    emails = node_entry.get(APPROVER_MEMBER_EMAILS_FIELD) or []
    if not isinstance(emails, list) or not all(isinstance(email, str) for email in emails):
        raise ValidationError(
            {
                APPROVER_MEMBER_EMAILS_FIELD: [
                    ErrorDetail("Must be a list of email addresses.", code="invalid")
                ]
            }
        )
    return emails


class HumanApprovalNodeImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    """A Human approval node in an export file.

    Member approvers travel as `approver_member_emails`, because user ids mean nothing
    in another installation or organization; the strategy maps them back on import.
    The choice settings of a form other than Choices are cleared, as the flow save clears them.
    The wait of a timeout that is on is checked as the flow save checks it; a timeout
    that is off is imported without its wait and its Timeout route.
    """

    node_type = serializers.CharField(required=False)
    graph = serializers.PrimaryKeyRelatedField(queryset=Graph.objects.all(), write_only=True)
    approver_member_emails = serializers.SerializerMethodField()
    choices = StrippedStringListField(default=list)
    # The range is checked in `validate`, and only while the timeout is on.
    timeout_seconds = serializers.IntegerField(allow_null=True, default=None)

    class Meta:
        model = HumanApprovalNode
        exclude = ["created_at", "updated_at", "created_by", "approver_users"]

    def get_approver_member_emails(self, node: HumanApprovalNode) -> list[str]:
        return sorted(user.email for user in node.approver_users.all())

    def validate(self, attrs: dict) -> dict:
        attrs.update(
            HumanApprovalNode.choice_settings_of_form(
                attrs.get("response_type", ApprovalResponseType.BOOLEAN),
                choices=attrs.get("choices"),
                allow_multiple_choices=attrs.get("allow_multiple_choices"),
                allow_other_answer=attrs.get("allow_other_answer"),
            )
        )
        if attrs.get("timeout_enabled"):
            timeout_error = HumanApprovalNodeValidator.timeout_error(attrs["timeout_seconds"])
            if timeout_error is not None:
                raise ValidationError({"timeout_seconds": [timeout_error]})
        else:
            attrs["timeout_seconds"] = None
            attrs["timeout_next_node_id"] = None
        return attrs
