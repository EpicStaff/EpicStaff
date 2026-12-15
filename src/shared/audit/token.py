AUDIT_TOKEN_ISSUER = "epicstaff-django-app"

# Creation time of the token's organization, in epoch seconds (a fraction keeps the
# microseconds). The auditor never returns an event older than it, so a reused
# organization id does not expose the audit trail of the deleted organization.
AUDIT_TOKEN_ORG_CREATED_AT_CLAIM = "org_created_at"
