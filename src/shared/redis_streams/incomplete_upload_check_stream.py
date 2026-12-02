"""Contract of the stream carrying incomplete-upload check requests from manager to django_app.

Manager adds one entry every few minutes; django_app reads the stream through one consumer
group, so exactly one django_app container runs each check. A stream of its own, apart from
the daily recycle-bin purge: its entries would otherwise push the purge request out of the
capped purge stream before it is read.
"""

INCOMPLETE_UPLOAD_CHECK_STREAM = "storage.incomplete_upload_check_requests"
INCOMPLETE_UPLOAD_CHECK_CONSUMER_GROUP = "django-incomplete-upload-check"
INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD = "requested_at"

# Approximate cap on the stream length: requests that were never consumed cannot pile up.
INCOMPLETE_UPLOAD_CHECK_STREAM_MAXLEN = 100
