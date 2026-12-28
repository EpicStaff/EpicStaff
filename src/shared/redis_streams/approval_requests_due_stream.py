"""Contract of the stream carrying due approval requests from manager to django_app.

Manager adds an entry when a decided request's resume seems lost (`resume_retry`) or when
a request's deadline passed (`expired`). django_app reads the stream through one consumer
group, so exactly one django_app container handles each entry.
"""

from enum import StrEnum

APPROVAL_REQUESTS_DUE_STREAM = "approval.requests_due"
APPROVAL_REQUESTS_DUE_CONSUMER_GROUP = "django-approval-sweep"
APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD = "request_id"
APPROVAL_REQUESTS_DUE_REASON_FIELD = "reason"
# Manager re-adds an entry on every sweep while its request is still due, so a trimmed
# entry is not lost.
APPROVAL_REQUESTS_DUE_STREAM_MAXLEN = 10000


class ApprovalRequestDueReason(StrEnum):
    RESUME_RETRY = "resume_retry"
    EXPIRED = "expired"
