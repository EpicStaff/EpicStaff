import { _IdGenerator } from '@angular/cdk/a11y';
import { Component, computed, inject, input, model, output, viewChild } from '@angular/core';
import { ControlContainer, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    CopyButtonComponent,
    TooltipComponent,
    WEBHOOK_TRIGGER_SELECT_HELP,
    WEBHOOK_TRIGGER_SELECT_LABEL,
    WebhookTriggerEnabledSwitchComponent,
    WebhookTriggerSelectComponent,
} from '@shared/components';
import {
    ActionCode,
    isWebhookTriggerOffline,
    ResourceCode,
    WebhookTriggerAuthKind,
    WebhookTriggerModel,
    webhookTriggerName,
} from '@shared/models';
import { WEBHOOK_TRIGGER_SWITCH_NEEDS_FLOWS_USE_MESSAGE } from '@shared/services';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { FlowReadOnlyService } from '../../../../services/flow-readonly.service';
import { FieldName } from '../../../../utils/diff';
import { DiffFieldMarkComponent } from '../../../diff-field-mark/diff-field-mark.component';
import { MissingReferenceNoteComponent } from '../../../missing-reference-note/missing-reference-note.component';
import { webhookTriggerNameFormat } from '../diff/webhook-trigger-name-format';

/** Added to the question asked before going offline: the trigger is not this flow's alone, and Save is not waited for. */
export const TRIGGER_SWITCH_SHARED_NOTE =
    'This applies right away and to everything that uses this trigger, not only this flow.';
/** In the switch's tooltip, which also describes it, while it can be used: the rest of the panel waits for Save. */
export const TRIGGER_SWITCH_HINT = 'Applies immediately, to everything that uses this trigger.';
export const TRIGGER_SWITCH_PREVIEW_REASON = "You can't take this trigger online or offline in a version preview.";
export const TRIGGER_SWITCH_VIEW_ONLY_REASON =
    "You can't take this trigger online or offline because you can only view this flow.";

/** Shown in place of the URL of a trigger that has none. */
export const TRIGGER_OFFLINE_NO_URL_TEXT = 'No URL while the trigger is offline.';
export const TRIGGER_TUNNEL_NOT_CONNECTED_TEXT = 'Tunnel not connected. Webhook service is not running.';
export const TRIGGER_URL_NOT_AVAILABLE_TEXT = 'Webhook URL not available.';

/** The node field the card edits; also the field its version diff mark and missing-reference note watch. */
const TRIGGER_FIELD: FieldName = 'webhook_trigger';

/**
 * The "Webhook Trigger" field of a trigger node panel (webhook and Telegram), as one card: the picked trigger with a
 * dot for its Online / Offline state, and under it the trigger's URL with a copy button and its Online switch.
 *
 * The trigger is picked through the panel form's `webhook_trigger` control: the card sits inside the panel's form and
 * binds the select to that control by name. The trigger the select resolves is the two-way `trigger`, which the card
 * also updates after a switch; the panel reads it (for the old URL line under the card) and may update it too (after
 * the old URL is stopped).
 *
 * The switch acts on the shared trigger at once, not on the flow's Save: its tooltip and the confirmation say so. It
 * is disabled, with the reason, wherever the trigger node cannot be changed (a viewer, a version preview, a user
 * without Flows:Use, whom the backend refuses the switch of a trigger flows use) or the user may not update webhook
 * triggers.
 */
@Component({
    selector: 'app-webhook-trigger-card',
    imports: [
        ReactiveFormsModule,
        MatTooltip,
        TooltipComponent,
        CopyButtonComponent,
        WebhookTriggerSelectComponent,
        WebhookTriggerEnabledSwitchComponent,
        DiffFieldMarkComponent,
        MissingReferenceNoteComponent,
    ],
    templateUrl: './webhook-trigger-card.component.html',
    styleUrls: ['./webhook-trigger-card.component.scss'],
    // The select binds to the panel form's control by name, so the card uses the panel's form as its own.
    viewProviders: [{ provide: ControlContainer, useFactory: () => inject(ControlContainer, { skipSelf: true }) }],
})
export class WebhookTriggerCardComponent {
    /** The picked trigger as resolved by the select (null: none, or one in the recycle bin), kept current after a switch. */
    readonly trigger = model<WebhookTriggerModel | null>(null);
    readonly disallowedAuthKinds = input<WebhookTriggerAuthKind[]>([]);
    /** Shown for a picked trigger whose auth kind this node does not support. */
    readonly disallowedTriggerMessage = input.required<string>();
    readonly readonly = input<boolean>(false);
    /** Every answer to a switch of the trigger, also one about a trigger no longer picked. */
    readonly switched = output<WebhookTriggerModel>();

    // Read by `triggerNameFormat` while the fields are set up, so it must stay declared above that field.
    private readonly triggerSelect = viewChild(WebhookTriggerSelectComponent);
    private readonly copyButton = viewChild(CopyButtonComponent);
    private readonly enabledSwitch = viewChild(WebhookTriggerEnabledSwitchComponent);

    protected readonly isOffline = computed(() => {
        const trigger = this.trigger();
        return trigger != null && isWebhookTriggerOffline(trigger);
    });
    protected readonly statusLabel = computed(() => (this.isOffline() ? 'Offline' : 'Online'));
    protected readonly url = computed(() => this.trigger()?.live_url ?? null);
    /** Why a picked trigger shows no URL. */
    protected readonly noUrlText = computed(() => {
        const trigger = this.trigger();
        if (trigger == null || trigger.live_url) return null;
        // Switched off: its URL answers 404 whatever the tunnel or address would say.
        if (isWebhookTriggerOffline(trigger)) return TRIGGER_OFFLINE_NO_URL_TEXT;
        // Only an ngrok trigger has a tunnel; a direct one is reached on the server's own address.
        return trigger.provider_type === 'ngrok' ? TRIGGER_TUNNEL_NOT_CONNECTED_TEXT : TRIGGER_URL_NOT_AVAILABLE_TEXT;
    });
    /** Names the trigger, as the copy button of its card under Settings > Webhook Triggers does. */
    protected readonly copyUrlLabel = computed(() => {
        const trigger = this.trigger();
        const name = trigger ? webhookTriggerName(trigger) : '';
        return name ? `Copy URL of ${name}` : 'Copy webhook URL';
    });
    /** Why the flow forbids the switch; null when only the webhook trigger permission decides. */
    protected readonly flowDisabledReason = computed<string | null>(() => {
        if (this.flowReadOnly.isPreview) return TRIGGER_SWITCH_PREVIEW_REASON;
        if (this.flowReadOnly.isReadOnly()) return TRIGGER_SWITCH_VIEW_ONLY_REASON;
        // The panel is read-only for this user too; the node's flow uses the trigger, so the backend would refuse.
        if (!this.flowReadOnly.canEditTriggerNodes()) return WEBHOOK_TRIGGER_SWITCH_NEEDS_FLOWS_USE_MESSAGE;
        return null;
    });
    protected readonly canSwitch = computed(
        () => this.flowDisabledReason() === null && this.permissions.can(ResourceCode.Webhooks, ActionCode.Update)
    );
    /** Why the last press of the switch changed nothing; shown under the card. */
    protected readonly switchError = computed(() => this.enabledSwitch()?.errorMessage() ?? null);
    /**
     * The field cannot be used (read-only here, its control disabled, or the triggers cannot be listed): the card does
     * not light up on hover or focus as if it could.
     */
    protected readonly fieldNonInteractive = computed(() => !(this.triggerSelect()?.isInteractive() ?? false));
    /** The list is open: focus is in its overlay, outside the card, which keeps its accent border meanwhile. */
    protected readonly listOpen = computed(() => this.triggerSelect()?.open() ?? false);
    /** The triggers the select listed name a changed trigger in the mark's tooltip; one not listed: `trigger #id`. */
    protected readonly triggerNameFormat = webhookTriggerNameFormat(this.triggerSelect);

    protected readonly triggerField = TRIGGER_FIELD;
    protected readonly triggerFields: readonly FieldName[] = [TRIGGER_FIELD];
    protected readonly label = WEBHOOK_TRIGGER_SELECT_LABEL;
    protected readonly labelId = inject(_IdGenerator).getId('app-webhook-trigger-card-label-');
    protected readonly help = WEBHOOK_TRIGGER_SELECT_HELP;
    protected readonly sharedTriggerNote = TRIGGER_SWITCH_SHARED_NOTE;
    protected readonly switchHint = TRIGGER_SWITCH_HINT;

    private readonly flowReadOnly = inject(FlowReadOnlyService);
    private readonly permissions = inject(PermissionsService);

    /** Takes the keyboard focus (e.g. after the focused Stop button of the old URL went away): the copy button, else the field. */
    focus(): void {
        const copyButton = this.copyButton();
        if (copyButton) copyButton.focus();
        else this.triggerSelect()?.focus();
    }

    protected onTriggerResolved(trigger: WebhookTriggerModel | null): void {
        this.trigger.set(trigger);
    }

    /**
     * Shown at once, before the select's list reloads. Not an edit of the node: the flow stays as it was, saved or not.
     * An answer after another trigger was picked is not shown: it would replace the new pick.
     */
    protected onSwitched(updated: WebhookTriggerModel): void {
        if (updated.id === this.trigger()?.id) this.trigger.set(updated);
        this.switched.emit(updated);
    }
}
