import { Component } from '@angular/core';

/**
 * "Offline", put next to the URL or status of a webhook trigger that is switched off (`isWebhookTriggerOffline`), in
 * the colours of a disabled channel's badge. Its URL then answers 404; the switch itself lives in Settings > Webhook
 * Triggers, in the trigger dialog and in the webhook and Telegram trigger node panels.
 */
@Component({
    selector: 'app-webhook-trigger-offline-tag',
    template: 'Offline',
    styleUrls: ['./webhook-trigger-offline-tag.component.scss'],
})
export class WebhookTriggerOfflineTagComponent {}
