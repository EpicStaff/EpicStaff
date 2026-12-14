import { Component, computed, input } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';

import {
    ApprovalDecidedMessageData,
    ApprovalOutcome,
    ApprovalRequestedMessageData,
    GraphMessage,
    MessageType,
} from '../../../../models/graph-session-message.model';
import { RuntimeNodeLabelPipe } from '../../../../pipes/runtime-node-label.pipe';

interface ApprovalCard {
    kind: 'requested' | ApprovalOutcome;
    icon: string;
    title: string;
    /** The request's message, or the approver's comment. */
    text: string | null;
}

const OUTCOME_ICONS: Record<ApprovalOutcome, string> = {
    approved: 'check',
    rejected: 'x',
    timeout: 'clock',
};

/** A Human approval node: the request it paused the session with, or the decision the session went on with. */
@Component({
    selector: 'app-approval-message',
    imports: [AppSvgIconComponent, RuntimeNodeLabelPipe],
    template: `
        @if (card(); as card) {
            <div
                class="session-message approval-container"
                [class]="'approval-container--' + card.kind"
            >
                <div class="approval-header">
                    <div class="icon-container">
                        <app-svg-icon
                            [icon]="card.icon"
                            size="1.25rem"
                        />
                    </div>
                    <h3>
                        <span class="node-name">{{ message().name | runtimeNodeLabel }}</span>
                        {{ card.title }}
                    </h3>
                </div>
                @if (card.text) {
                    <p class="approval-text">{{ card.text }}</p>
                }
            </div>
        }
    `,
    styles: [
        `
            .approval-container {
                --approval-accent: var(--color-status-waiting);
                background-color: var(--color-nodes-background);
                border-radius: 8px;
                padding: var(--message-padding, 0.5rem 1rem);
                box-shadow: var(--shadow-message-card);
                border-left: 4px solid var(--approval-accent);
            }

            .approval-container--approved {
                --approval-accent: var(--color-ks-status-new);
            }

            .approval-container--rejected {
                --approval-accent: var(--color-ks-status-failed);
            }

            .approval-container--timeout {
                --approval-accent: var(--color-ks-status-warning);
            }

            .approval-header {
                display: flex;
                align-items: center;
            }

            .icon-container {
                width: 28px;
                height: 28px;
                border-radius: 50%;
                background-color: var(--approval-accent);
                display: flex;
                align-items: center;
                justify-content: center;
                margin-right: 20px;
                flex-shrink: 0;
                color: var(--gray-900);
            }

            h3 {
                margin: 0;
                color: var(--gray-100);
                font-size: var(--text-body-medium-size);
                font-weight: var(--text-body-medium-weight);
                line-height: var(--text-body-medium-line-height);
            }

            .node-name {
                margin-right: 0.5rem;
                color: var(--approval-accent);
                font-weight: var(--text-body-weight);
            }

            // Under the title, in line with it; keeps the line breaks the flow or the approver wrote.
            .approval-text {
                margin: 0.5rem 0 0.25rem 48px;
                color: var(--gray-200);
                white-space: pre-wrap;
                overflow-wrap: anywhere;
            }
        `,
    ],
})
export class ApprovalMessageComponent {
    readonly message = input.required<GraphMessage>();

    protected readonly card = computed<ApprovalCard | null>(() => {
        const data = this.message().message_data;
        if (data?.message_type === MessageType.APPROVAL_REQUESTED) return requestedCard(data);
        if (data?.message_type === MessageType.APPROVAL_DECIDED) return decidedCard(data);
        return null;
    });
}

function requestedCard(data: ApprovalRequestedMessageData): ApprovalCard {
    return { kind: 'requested', icon: 'hourglass', title: 'Approval requested', text: data.message };
}

function decidedCard(data: ApprovalDecidedMessageData): ApprovalCard {
    return {
        kind: data.decision,
        icon: OUTCOME_ICONS[data.decision],
        title: decisionTitle(data),
        text: data.comment,
    };
}

function decisionTitle(data: ApprovalDecidedMessageData): string {
    switch (data.decision) {
        case 'approved':
            return `Approved by ${data.decided_by_display}`;
        case 'rejected':
            return `Rejected by ${data.decided_by_display}`;
        case 'timeout':
            return 'Timed out';
    }
}
