"""SQL the manager's session sweeps run, kept here so django_app tests run it on the real schema.

Manager has no ORM: it runs these through SQLAlchemy `text()`, which binds `:name`
parameters. Neither string may contain a percent sign, so a test can turn the binds into
the `%(name)s` form Django's cursor uses without escaping anything else.
"""

# Sessions past their time to live. `time_to_live = 0` never expires. A session waiting for
# approval is left out: a person may take longer than the time to live, and crew does not
# hold the session meanwhile. The running stretches before a pause count too: each pause adds
# its stretch to `time_to_live_used`, so a resumed session gets only the rest, and one with
# nothing left is overdue on the next sweep.
OVERDUE_SESSION_IDS_SQL = """
SELECT id
FROM tables_session
WHERE status IN ('run', 'pending')
  AND time_to_live != 0
  AND status_updated_at + make_interval(secs => time_to_live - time_to_live_used) < now()
"""

# Decided requests whose resume crew never picked up: the session is still `pending` too long
# after the decision. The k-th retry waits k times `:retry_after_seconds` after the previous
# one, so with n retries made the request is due `:retry_after_seconds * (n + 1) * (n + 2) / 2`
# after the decision: 60, 180, 360, 600, 900 s with a 60 s base for the 5 retries. The 6th
# due entry, 1260 s (21 min) after the decision, gives up and ends the session as an error.
# django_app's ResumeRetryService checks the same rule again under its lock.
# The product of two consecutive integers is even, so the integer division is exact. Only
# the session's newest request counts; an older one was resumed already. A cancelled request
# never resumes its session.
REQUESTS_TO_RETRY_SQL = """
SELECT approval.id
FROM tables_approvalrequest AS approval
JOIN tables_session AS paused_session ON paused_session.id = approval.session_id
WHERE paused_session.status = 'pending'
  AND approval.status IN ('approved', 'rejected', 'answered', 'timed_out')
  AND approval.decided_at < now() - make_interval(
      secs => :retry_after_seconds
          * (approval.resume_attempts + 1) * (approval.resume_attempts + 2) / 2
  )
  AND NOT EXISTS (
      SELECT 1
      FROM tables_approvalrequest AS newer
      WHERE newer.session_id = approval.session_id
        AND newer.id > approval.id
  )
ORDER BY approval.id
"""

# Open requests past their deadline. A request stays here until django_app times it out, so
# it is found again on every sweep; django_app's consumer ignores the repeats. Keep the WHERE
# in step with the partial index `approval_request_open_deadline`, or Postgres cannot use it.
EXPIRED_REQUESTS_SQL = """
SELECT id
FROM tables_approvalrequest
WHERE status = 'pending'
  AND expires_at IS NOT NULL
  AND expires_at <= now()
ORDER BY id
"""
