from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail, ValidationError

from tables.models import Graph, HumanApprovalNode
from tables.serializers.utils.list_fields import StrippedStringListField
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin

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
    """

    node_type = serializers.CharField(required=False)
    graph = serializers.PrimaryKeyRelatedField(queryset=Graph.objects.all(), write_only=True)
    approver_member_emails = serializers.SerializerMethodField()
    choices = StrippedStringListField(default=list)

    class Meta:
        model = HumanApprovalNode
        exclude = ["created_at", "updated_at", "created_by", "approver_users"]

    def get_approver_member_emails(self, node: HumanApprovalNode) -> list[str]:
        return sorted(user.email for user in node.approver_users.all())
