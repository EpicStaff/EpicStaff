import { Component, computed, input } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { StatusBadgeComponent, StatusBadgeTone } from '@shared/components';

import { ChatBinding } from '../../models/chat.model';
import { bindingStatus, CHAT_BINDING_STATUS_LABELS, ChatBindingStatus } from '../../utils/binding-status.util';

const CHAT_BINDING_STATUS_TONES: Record<ChatBindingStatus, StatusBadgeTone> = {
    live: 'success',
    paused: 'neutral',
    broken: 'error',
};

/** The Live / Paused / Broken status chip of a binding; a broken one tells why on hover and keyboard focus. */
@Component({
    selector: 'app-chat-binding-status',
    imports: [MatTooltipModule, StatusBadgeComponent],
    template: `<app-status-badge
        class="binding-status"
        matTooltipPosition="below"
        [label]="label()"
        [tone]="tone()"
        [attr.tabindex]="reason() ? 0 : null"
        [matTooltip]="reason() ?? ''"
        [matTooltipDisabled]="!reason()"
    />`,
    styleUrl: './chat-binding-status.component.scss',
})
export class ChatBindingStatusComponent {
    readonly binding = input.required<ChatBinding>();

    readonly status = computed(() => bindingStatus(this.binding()));
    readonly label = computed(() => CHAT_BINDING_STATUS_LABELS[this.status()]);
    protected readonly tone = computed(() => CHAT_BINDING_STATUS_TONES[this.status()]);
    // What the operator has to fix; null unless broken.
    protected readonly reason = computed(() => this.binding().broken_reason || null);
}
