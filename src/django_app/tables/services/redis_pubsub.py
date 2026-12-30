import contextlib
import json
import os
import time
from collections import defaultdict
from datetime import datetime

import redis
from django.conf import settings
from django.db import close_old_connections, reset_queries, transaction
from django.utils import timezone
from src.shared.models import (
    CodeResultData,
    CodeResultRecipient,
    StorageMutationEvent,
    WebhookEventData,
)
from src.shared.redis_keys import (
    SESSION_STATUS_CHANNEL_PATTERN,
    code_result_channel,
    session_final_variables_key,
)
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import (
    ApprovalRequest,
    Session,
    SessionCheckpoint,
    SessionStorageFile,
    StorageFile,
)
from tables.services.approvals.approval_events import ApprovalEvent, ApprovalEventPublisher
from tables.services.persistent_variables_service import PersistentVariablesService
from tables.services.run_python_code_service import RunPythonCodeService
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tables.services.session_callbacks.service import SessionCallbackService
from tables.services.session_token_usage import SessionTokenUsageCounter
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService
from tables.utils.memory_trim import start_periodic_malloc_trim
from utils.logger import logger

# How long one read waits for a message. get_message() returns as soon as one arrives, so
# this only bounds an idle wait; a shorter one turns the loop into a busy poll.
READ_TIMEOUT_SECONDS = 1.0

# The listener handles one message at a time: a handler this slow holds back every
# message behind it, session statuses included, so it is logged as a warning.
SLOW_HANDLER_SECONDS = 1.0

_FINISHED_STATUSES = (
    Session.SessionStatus.END,
    Session.SessionStatus.ERROR,
    Session.SessionStatus.STOP,
    Session.SessionStatus.EXPIRED,
)
_ACTIVE_STATUSES = (
    Session.SessionStatus.PENDING,
    Session.SessionStatus.RUN,
    Session.SessionStatus.WAIT_FOR_USER,
)
# Statuses published before the stored one was written, so storing them would move the
# session back. A status arrives late because Django writes some statuses to the row itself
# before publishing them (pause, decision, local stop), while crew's arrive here first.
# - A finished session never runs again; `expired` also never replaces `end` or `error`.
# - `wait_for_user` is only published by Django's pause, after the row holds it: arriving
#   over any other stored status, it is the pause's own late status (a `pending` or `run`
#   one means the session was decided or already runs again since).
# - `wait_for_user` is written by the pause while the session is `pending` or `run`: a
#   `run` or `pending` then was published before the pause.
# - A waiting session ends only by a user's stop or its approval's expiry, never by the
#   session time to live: crew publishes `expired` for every timed-out session it does not
#   hold, a waiting one included.
STALE_STATUSES_BY_STORED_STATUS = {
    Session.SessionStatus.PENDING: (Session.SessionStatus.WAIT_FOR_USER,),
    Session.SessionStatus.RUN: (Session.SessionStatus.WAIT_FOR_USER,),
    Session.SessionStatus.WAIT_FOR_USER: (
        Session.SessionStatus.PENDING,
        Session.SessionStatus.RUN,
        Session.SessionStatus.EXPIRED,
    ),
    Session.SessionStatus.END: (*_ACTIVE_STATUSES, Session.SessionStatus.EXPIRED),
    Session.SessionStatus.ERROR: (*_ACTIVE_STATUSES, Session.SessionStatus.EXPIRED),
    Session.SessionStatus.STOP: _ACTIVE_STATUSES,
    Session.SessionStatus.EXPIRED: _ACTIVE_STATUSES,
}
# A paused session's checkpoint is no longer needed once crew runs it again or it ends.
CHECKPOINT_RELEASING_STATUSES = (Session.SessionStatus.RUN, *_FINISHED_STATUSES)


class RedisPubSub:
    def __init__(self):
        self.handlers = {}
        self.pattern_handlers = {}
        self.redis_client = self._create_redis_client()
        self.pubsub = self.redis_client.pubsub()
        self.persistent_variables_service = PersistentVariablesService()
        self.session_callback_service = SessionCallbackService()

    @staticmethod
    def _create_redis_client() -> redis.Redis:
        logger.debug(f"Redis host: {settings.REDIS_HOST}")
        logger.debug(f"Redis port: {settings.REDIS_PORT}")
        return redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            username=settings.REDIS_USER,
            password=settings.REDIS_PASSWORD,
            decode_responses=True,
        )

    def _reconnect(self):
        with contextlib.suppress(Exception):
            self.pubsub.close()
        with contextlib.suppress(Exception):
            self.redis_client.close()
        self.redis_client = self._create_redis_client()
        self.pubsub = self.redis_client.pubsub()

    def subscribe_to_channels(self):
        # Called again after every reconnect: the new pubsub starts with no subscriptions.
        if self.handlers:
            self.pubsub.subscribe(**self.handlers)
        if self.pattern_handlers:
            self.pubsub.psubscribe(**self.pattern_handlers)

    def set_handler(
        self, message_channel: str, handler: callable, *, log_every_duration: bool = False
    ):
        if message_channel:
            self.handlers[message_channel] = _timed(message_channel, handler, log_every_duration)
            logger.success(f"Set handler for {message_channel}")

    def set_pattern_handler(self, channel_pattern: str, handler: callable):
        """Register a handler for every channel matching a glob-style pattern.

        The pattern must not match a channel registered with ``set_handler``:
        Redis would deliver a message on it twice, once as ``message`` and once
        as ``pmessage``.
        """
        self.pattern_handlers[channel_pattern] = _timed(channel_pattern, handler)
        logger.success("Set handler for pattern {}", channel_pattern)

    def session_status_handler(self, message: dict):
        try:
            logger.debug("Received message from session_status_handler: {}", message)
            data = json.loads(message["data"])
            close_old_connections()
            should_revoke_credentials = False
            session_id_for_revoke = None
            with transaction.atomic():
                # Locked so the token total read below cannot interleave with
                # GraphMessageStore storing it: whichever runs second stores the full one.
                # NO KEY UPDATE: it does not wait for the KEY SHARE locks of message inserts.
                # Only the fields used here and after the commit: variables and
                # status_data are large JSON this handler never reads.
                session = (
                    Session.objects.select_for_update(no_key=True)
                    .only("id", "status", "finished_at", "graph_id")
                    .get(id=data["session_id"])
                )
                if data["status"] in STALE_STATUSES_BY_STORED_STATUS.get(session.status, ()):
                    logger.warning(
                        "Session {}: ignoring stale status {} over {}",
                        session.pk,
                        data["status"],
                        session.status,
                    )
                    return

                status_data = data.get("status_data", {})
                final_variables = None
                if data["status"] == Session.SessionStatus.END:
                    final_variables = self._read_session_final_variables(data["session_id"])
                    if final_variables is not None:
                        status_data["variables"] = final_variables
                status_data["total_token_usage"] = SessionTokenUsageCounter(self.redis_client).read(
                    data["session_id"]
                )
                # .update() skips Session.save(), which sets status_updated_at the same
                # way; the manager counts time_to_live from it.
                status_change_fields = (
                    {"status_updated_at": timezone.now()}
                    if data["status"] != session.status
                    else {}
                )
                updated_rows = Session.objects.filter(pk=session.pk).update(
                    status=data["status"],
                    **status_change_fields,
                    status_data=status_data,
                    token_usage=status_data["total_token_usage"],
                    finished_at=session.finished_at
                    or (
                        timezone.now()
                        if data["status"]
                        in [
                            Session.SessionStatus.END,
                            Session.SessionStatus.ERROR,
                            Session.SessionStatus.EXPIRED,
                            Session.SessionStatus.STOP,
                        ]
                        else None
                    ),
                )
                if updated_rows == 0:
                    logger.warning(
                        f"Session {session.pk} was deleted concurrently, skipping status update"
                    )
                    return
                if data["status"] in CHECKPOINT_RELEASING_STATUSES:
                    # Kept while `pending`: a resume crew never received is sent again from it.
                    SessionCheckpoint.objects.filter(session_id=session.pk).delete()
                if data["status"] in _FINISHED_STATUSES:
                    # A finished session never resumes, so nobody may decide its open request.
                    cancelled_request_ids = list(
                        ApprovalRequest.objects.filter(
                            session_id=session.pk, status=ApprovalRequest.Status.PENDING
                        ).values_list("pk", flat=True)
                    )
                    if cancelled_request_ids:
                        ApprovalRequest.objects.filter(
                            pk__in=cancelled_request_ids, status=ApprovalRequest.Status.PENDING
                        ).update(status=ApprovalRequest.Status.CANCELLED, decided_at=timezone.now())
                        transaction.on_commit(
                            lambda: ApprovalEventPublisher().publish(
                                cancelled_request_ids, ApprovalEvent.CLOSED
                            ),
                            robust=True,
                        )
                try:
                    self.session_callback_service.enqueue(
                        session_id=session.pk,
                        status=data["status"],
                        token_usage=status_data["total_token_usage"],
                    )
                # a callback failure must never roll back the session status
                except Exception as exc:
                    logger.error(
                        "Session {} callback enqueue failed; the row stays registered: {}",
                        session.pk,
                        exc,
                    )

                # Defer credential revocation to after transaction commit to avoid holding
                # a lock during a potentially long network call (10-15s with retries).
                if data["status"] in [
                    Session.SessionStatus.END,
                    Session.SessionStatus.ERROR,
                    Session.SessionStatus.STOP,
                    Session.SessionStatus.EXPIRED,
                ]:
                    should_revoke_credentials = True
                    session_id_for_revoke = session.id
            # After the commit: the row lock is released, so these steps do not hold
            # back GraphMessageStore, and a failure in them cannot undo the status.
            if data["status"] in [
                Session.SessionStatus.END,
                Session.SessionStatus.ERROR,
            ]:
                self._persist_finished_session(session, final_variables)

            # Revoke credentials after transaction commits, not holding any lock.
            # Failure is not fatal — the row can be retried or manually cleaned later.
            if should_revoke_credentials and session_id_for_revoke is not None:
                transaction.on_commit(
                    lambda: session_credential_service.revoke_for_session(session_id_for_revoke),
                    robust=True,
                )

        except Exception as e:
            logger.error(f"Error handling session_status message: {e}")

    def _persist_finished_session(self, session: Session, final_variables: dict | None) -> None:
        # Each step is atomic on its own and logged on failure: one failing must not
        # skip the other.
        try:
            with transaction.atomic():
                self.persistent_variables_service.persist_session_results(
                    session=session,
                    final_variables=final_variables,
                )
        except Exception:
            logger.exception("Could not persist the results of session {}", session.pk)
        try:
            with transaction.atomic():
                self._save_session_storage_files(session=session)
        except Exception:
            logger.exception("Could not link the storage files of session {}", session.pk)

    def _read_session_final_variables(self, session_id: int) -> dict | None:
        # Not deleted after reading: the key expires on its own, so a redelivered
        # `end` status and the SSE views still find it.
        raw_variables = self.redis_client.get(session_final_variables_key(session_id))
        if raw_variables is None:
            logger.warning("No final variables stored for session {}", session_id)
            return None
        return json.loads(raw_variables)

    def code_results_handler(self, message: dict):
        result = None
        saved = None
        try:
            logger.debug("Received message from code_result_handler: {}", message)
            result = CodeResultData.model_validate_json(message["data"])
            close_old_connections()
            saved = RunPythonCodeService().save_execution_result(result)
            if not saved:
                logger.debug(f"No pending execution for {result.execution_id}, skipping")
        except Exception as e:
            logger.error(f"Error handling code_results message: {e}")
        finally:
            # The sandbox has finished the run, so its credentials go even when saving the
            # result failed; only a result no pending run was waiting for leaves them alone.
            if result is not None and saved is not False:
                session_credential_service.revoke_for_test_run(result.execution_id)

    def storage_mutations_handler(self, message: dict):
        try:
            logger.debug("Received storage mutation event: {}", message)
            data = json.loads(message["data"])
            event = StorageMutationEvent.model_validate(data)

            org_prefix = event.org_prefix

            try:
                org_id = int(org_prefix.split("_", 1)[1])
            except (IndexError, ValueError):
                logger.error(f"Invalid org_prefix format: {org_prefix}")
                return

            close_old_connections()

            from tables.services.storage_service.quota import is_over_quota
            from tables.validators.file_upload_validator import FileValidator

            file_validator = FileValidator()

            for mutation in event.mutations:
                rel_path = mutation.path

                if rel_path and rel_path.startswith(org_prefix + "/"):
                    rel_path = rel_path[len(org_prefix) + 1 :]

                # One bad mutation must not drop the rest of the batch or the bookkeeping below.
                try:
                    if mutation.op == "write":
                        if file_validator.is_executable_filename(rel_path):
                            # Not indexed, so never visible or downloadable. Not deleted
                            # either: the path comes from code that can forge it.
                            logger.warning(
                                "Not indexing executable file {} written to storage in org {}",
                                rel_path,
                                org_id,
                            )
                        else:
                            self._record_external_write(org_id, rel_path)
                    elif mutation.op == "delete":
                        self._record_external_delete(org_id, rel_path)
                except Exception:
                    logger.exception(
                        "Could not sync storage {} of {} in org {}", mutation.op, rel_path, org_id
                    )

            if event.session_id is not None:
                redis_key = f"session:{event.session_id}:storage_mutations"

                for mutation in event.mutations:
                    rel_path = mutation.path

                    if rel_path and rel_path.startswith(org_prefix + "/"):
                        rel_path = rel_path[len(org_prefix) + 1 :]

                    entry = f"{org_id}:{rel_path}"

                    if mutation.op == "write":
                        if file_validator.is_executable_filename(rel_path):
                            continue
                        self.redis_client.sadd(redis_key, entry)
                    elif mutation.op == "delete":
                        self.redis_client.srem(redis_key, entry)

                self.redis_client.expire(redis_key, 7200)

            # Agent writes are already stored, so they cannot be rejected; flag them.
            if any(mutation.op == "write" for mutation in event.mutations) and is_over_quota(
                org_id
            ):
                logger.warning(
                    "Org {} is over its storage quota after agent writes (execution {})",
                    org_id,
                    event.execution_id,
                )

        except Exception as e:
            logger.error(f"Error handling storage_mutations message: {e}")

    @staticmethod
    def _record_external_delete(org_id: int, rel_path: str) -> None:
        """Drop the index rows of a reported delete only if the object is really gone.

        Mutations are hints from code that can forge them, so a delete of something still
        stored is ignored. If the store can't be asked the rows stay.
        """
        from tables.services.storage_service import get_storage_manager

        try:
            dropped = get_storage_manager().record_external_delete(org_id, rel_path)
        except Exception:
            logger.exception(
                "Could not check storage for {} in org {}; keeping its rows", rel_path, org_id
            )
            return
        if not dropped:
            logger.warning(
                "Ignoring reported delete of {} in org {}: it is still in storage", rel_path, org_id
            )

    @staticmethod
    def _record_external_write(org_id: int, rel_path: str) -> None:
        """Record an agent write at its stored size; if the store can't be asked, without a size.

        A write the store has no object for, or whose path is not a valid storage path,
        is skipped: the report is a hint, not proof.
        """
        from tables.services.storage_service import get_storage_manager
        from tables.services.storage_service.db_sync import StorageFileSync

        try:
            get_storage_manager().record_external_write(org_id, rel_path)
        except FileNotFoundError:
            logger.warning(
                "Skipping storage write of {} in org {}: no such object", rel_path, org_id
            )
        except ValueError:
            logger.warning(
                "Skipping storage write of {} in org {}: not a valid storage path",
                rel_path,
                org_id,
            )
        except Exception:
            logger.exception(
                "Could not read the stored size of {} in org {}; recording it without one",
                rel_path,
                org_id,
            )
            StorageFileSync.on_upload(org_id, rel_path)

    def webhook_events_handler(self, message: dict):
        try:
            logger.debug("Received webhook event: {}", message)
            data = WebhookEventData.model_validate_json(message["data"])
        except Exception as e:
            logger.error(f"Error handling webhook_events_handler message: {e}")
            return

        path = data.path.rstrip("/")
        close_old_connections()

        try:
            WebhookTriggerService().handle_webhook_trigger(
                path=path,
                payload=data.payload,
                config_id=data.config_id,
            )
        except Exception:
            logger.exception(f"Error in generic webhook_trigger handling for path={path}")

        try:
            TelegramTriggerService().handle_telegram_trigger(
                path=path,
                payload=data.payload,
                config_id=data.config_id,
            )
        except Exception:
            logger.exception(f"Error in telegram_trigger handling for path={path}")

    def request_webhook_update_handler(self, message: dict):
        try:
            logger.debug("Received request to update webhook")
            close_old_connections()
            registered = WebhookTriggerService().register_webhooks()
            if not registered:
                raise ValueError("0 services listened for registration")
        except Exception as e:
            logger.error(f"Error updating webhook with current webhook configurations {e}")

    def _save_session_storage_files(self, session: Session):
        try:
            redis_key = f"session:{session.id}:storage_mutations"
            members = self.redis_client.smembers(redis_key)

            if not members:
                return

            paths_by_org = defaultdict(set)
            for member in members:
                try:
                    member_str = member.decode() if isinstance(member, bytes) else member
                    org_id_str, path = member_str.split(":", 1)
                    paths_by_org[int(org_id_str)].add(path)
                except ValueError as e:
                    logger.warning(f"Skipping malformed session storage entry '{member}': {e}")

            # One query per org, not one per file; a path with no row is skipped.
            file_refs = [
                SessionStorageFile(session=session, storage_file=storage_file)
                for org_id, paths in paths_by_org.items()
                for storage_file in StorageFile.objects.filter(org_id=org_id, path__in=paths)
            ]

            if file_refs:
                SessionStorageFile.objects.bulk_create(file_refs, ignore_conflicts=True)

            self.redis_client.delete(redis_key)

        except Exception as e:
            logger.error(f"Error saving session storage files: {e}")

    def listen_for_messages(self):
        try:
            self._dispatch_next_message()
        finally:
            # With DEBUG on, Django keeps every executed query, parameters included, in
            # connection.queries_log. Only the HTTP request cycle clears it, and the
            # workers have none, so a 300 KB insert would stay alive forever. Reset after
            # every read: get_message() runs the registered handlers itself.
            reset_queries()

    def _dispatch_next_message(self):
        message = None
        try:
            # Calls the handler registered for the message's channel or pattern, and
            # then returns None.
            message = self.pubsub.get_message(
                ignore_subscribe_messages=True, timeout=READ_TIMEOUT_SECONDS
            )
        except (redis.ConnectionError, redis.TimeoutError) as e:
            logger.error(f"Error while listening for Redis messages: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error while listening for Redis messages: {e}")

        if message:
            channel = message.get("channel", "")
            handler = self.handlers.get(channel)
            if handler:
                try:
                    handler(message)
                except Exception as e:
                    logger.error(f"Error in handler for channel {channel}: {e}")
            else:
                logger.warning(f"No handler found for channel: {channel}")

    def _run_with_reconnect(self, label: str, inner_loop):
        while True:
            try:
                self.subscribe_to_channels()
                inner_loop()
            except Exception as e:
                logger.error(f"Redis {label} disconnected, reconnecting in 1s: {e}")
                time.sleep(1)
                self._reconnect()

    def listen_for_redis_messages_worker(self):
        logger.info(f"Start worker {os.getpid()} listening for Redis messages...")
        start_periodic_malloc_trim()
        self.set_pattern_handler(SESSION_STATUS_CHANNEL_PATTERN, self.session_status_handler)
        self.set_handler(
            code_result_channel(settings.CODE_RESULT_CHANNEL, CodeResultRecipient.DJANGO),
            self.code_results_handler,
        )
        # The trigger handlers start sessions inside this loop; their duration on every
        # call shows how long the messages behind them wait.
        self.set_handler(
            settings.WEBHOOK_MESSAGE_CHANNEL, self.webhook_events_handler, log_every_duration=True
        )
        self.set_handler(
            settings.REQUEST_WEBHOOK_UPDATE_CHANNEL, self.request_webhook_update_handler
        )
        self.set_handler(
            settings.SCHEDULE_CHANNEL, self.schedule_channel_handler, log_every_duration=True
        )
        self.set_handler(settings.STORAGE_MUTATION_CHANNEL, self.storage_mutations_handler)

        def inner_loop():
            while True:
                self.listen_for_messages()

        self._run_with_reconnect("listener", inner_loop)

    def schedule_channel_handler(self, message: dict):
        """Router for schedule_channel messages coming from Manager.

        Channel direction rules:
          - 'node_update' is Django → Manager; we see the echo of our own
            post_save publish and skip it silently here.
          - 'run_session', 'deactivate' and 'missed' are Manager → Django and
            are the only actions consumed on this side.

        Supported actions:
          - 'run_session' → start a session via ScheduleTriggerService
            (guard checks + run_session + increment_runs in one transaction; the
            session is published to crew only after it commits)
          - 'deactivate'  → set is_active=False (published by Manager after a
            once-mode fire or when APScheduler auto-removes a job, e.g. when
            end_date is reached)
          - 'missed'      → set is_active=False and record missed_run_at
            (a once-mode run was missed while Manager was down)

        Input:
            message["data"] — JSON string:
            {"action": "run_session"|"deactivate", "node_id": <int>}
            {"action": "missed", "node_id": <int>, "scheduled_at": <ISO 8601 UTC>}
        """
        try:
            logger.debug("[SchedulePubSub] Received: {}", message)
            data = json.loads(message["data"])
            action = data.get("action")

            if action == "node_update":
                return

            node_id = data.get("node_id")
            if not node_id:
                logger.warning("[SchedulePubSub] node_id missing in message")
                return

            if action == "run_session":
                self._handle_schedule_run_session(node_id)
            elif action == "deactivate":
                self._handle_schedule_deactivate(node_id)
            elif action == "missed":
                self._handle_schedule_missed(node_id, data.get("scheduled_at"))
            else:
                logger.warning(f"[SchedulePubSub] Unknown action: {action}")
        except Exception as e:
            logger.error(f"[SchedulePubSub] Error handling message: {e}")

    def _handle_schedule_run_session(self, node_id: int):
        """
        Starts a graph session via ScheduleTriggerService.

        All business logic is encapsulated in the service:
          - guard checks (start_date, end_date, max_runs)
          - select_for_update(skip_locked=True) for race condition protection
          - run_session(), whose publish to crew waits for the transaction to commit
          - atomic current_runs increment via F()

        Input:  node_id — PK of the ScheduleTriggerNode
        """
        try:
            close_old_connections()
            ScheduleTriggerService().handle_schedule_trigger(node_id)
            logger.info(f"[SchedulePubSub] run_session completed for node {node_id}")
        except Exception as e:
            logger.error(f"[SchedulePubSub] Error in run_session for node {node_id}: {e}")

    def _handle_schedule_deactivate(self, node_id: int):
        try:
            close_old_connections()
            ScheduleTriggerService().deactivate_node(node_id)
        except Exception as e:
            logger.error(f"[SchedulePubSub] Error deactivating node {node_id}: {e}")

    def _handle_schedule_missed(self, node_id: int, raw_scheduled_at):
        try:
            scheduled_at = datetime.fromisoformat(raw_scheduled_at)
        except (TypeError, ValueError):
            logger.warning(
                f"[SchedulePubSub] Invalid scheduled_at {raw_scheduled_at!r} "
                f"in 'missed' for node {node_id}"
            )
            return
        if scheduled_at.tzinfo is None:
            logger.warning(
                f"[SchedulePubSub] scheduled_at {raw_scheduled_at!r} in 'missed' "
                f"for node {node_id} has no timezone"
            )
            return
        try:
            close_old_connections()
            ScheduleTriggerService().mark_missed(node_id, scheduled_at)
        except Exception as e:
            logger.error(f"[SchedulePubSub] Error marking missed run for node {node_id}: {e}")


def _timed(label: str, handler: callable, log_every_duration: bool = False) -> callable:
    """Wrap a handler to log how long it ran: always at INFO when ``log_every_duration``,
    and as a warning whenever it ran ``SLOW_HANDLER_SECONDS`` or longer."""

    def timed_handler(message: dict):
        started_at = time.monotonic()
        try:
            return handler(message)
        finally:
            duration_seconds = time.monotonic() - started_at
            if duration_seconds >= SLOW_HANDLER_SECONDS:
                logger.warning(
                    "Handler for {} took {:.0f} ms; the messages behind it waited",
                    label,
                    duration_seconds * 1000,
                )
            elif log_every_duration:
                logger.info("Handler for {} took {:.0f} ms", label, duration_seconds * 1000)

    return timed_handler
