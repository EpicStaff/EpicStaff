import { ToastService } from '../../services/notifications';
import { WebhookTriggerModel } from '../models/webhook-trigger/webhook-trigger.model';

/** Long enough to read the backend's explanation; the toast also stays while the pointer is on it. */
const TELEGRAM_REGISTRATION_WARNING_DURATION_MS = 15_000;

/**
 * Shows the backend's `telegram_registration_warning` of a webhook trigger write, as it is: the write was saved, but
 * the trigger's Telegram bots could not be registered at its URL again, so they get nothing until someone does.
 * Called by the component that started the write, once per answer; does nothing when the answer has no warning.
 */
export function showTelegramRegistrationWarning(toastService: ToastService, trigger: WebhookTriggerModel): void {
    const warning = trigger.telegram_registration_warning;
    if (!warning) return;
    toastService.warning(warning, TELEGRAM_REGISTRATION_WARNING_DURATION_MS, undefined, { fullText: true });
}
