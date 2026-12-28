import { Component, computed, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { NODE_COLORS, NODE_ICONS, NodeType } from '@shared/models';

import {
    ApprovalDecidedMessageData,
    ApprovalOutcome,
    ApprovalRequestedMessageData,
    GraphMessage,
    MessageType,
} from '../../../../models/graph-session-message.model';
import { RuntimeNodeLabelPipe } from '../../../../pipes/runtime-node-label.pipe';

interface ApprovalCard {
    /** The decision, shown by its own icon and colour next to the title; null while the request waits. */
    outcome: ApprovalOutcome | null;
    title: string;
    /** The options picked or the text written; null for a Boolean form, which the title already says. */
    answer: string | null;
    /** The request's message, or the approver's comment. */
    text: string | null;
}

const OUTCOME_ICONS: Record<ApprovalOutcome, string> = {
    approved: 'check',
    rejected: 'x',
    answered: 'message',
    timeout: 'clock',
};

/** A Human approval node: the request it paused the session with, or the decision the session went on with. */
@Component({
    selector: 'app-approval-message',
    imports: [AppSvgIconComponent, MatTooltip, RuntimeNodeLabelPipe, TooltipOnOverflowDirective],
    template: `
        @if (card(); as card) {
            <div
                class="session-message approval-container"
                [style.--approval-accent]="nodeColor"
            >
                <div class="approval-header">
                    <div class="icon-container">
                        <i
                            [class]="nodeIcon"
                            aria-hidden="true"
                        ></i>
                    </div>
                    <h3>
                        <span class="node-name">{{ message().name | runtimeNodeLabel }}</span>
                        @if (card.outcome; as outcome) {
                            <app-svg-icon
                                class="outcome-icon"
                                [class]="'outcome-icon--' + outcome"
                                [icon]="outcomeIcons[outcome]"
                                size="1rem"
                            />
                        }
                        {{ card.title }}
                    </h3>
                </div>
                @if (card.answer) {
                    <p
                        class="approval-answer"
                        matTooltipClass="multiline-tooltip allow-scroll-tooltip"
                        appTooltipOnOverflow
                        [matTooltip]="card.answer"
                    >
                        <span class="approval-answer__label">Answer:</span>
                        <span class="approval-answer__value">{{ card.answer }}</span>
                    </p>
                }
                @if (card.text) {
                    <p class="approval-text">{{ card.text }}</p>
                }
            </div>
        }
    `,
    styles: [
        `
            .approval-container {
                background-color: var(--color-nodes-background);
                border-radius: 8px;
                padding: var(--message-padding, 0.5rem 1rem);
                box-shadow: var(--shadow-message-card);
                border-left: 4px solid var(--approval-accent);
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
                font-size: 1rem;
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

            .outcome-icon {
                display: inline-flex;
                margin-right: 0.25rem;
                vertical-align: -0.125rem;
            }

            .outcome-icon--approved {
                color: var(--color-ks-status-new);
            }

            .outcome-icon--rejected {
                color: var(--color-ks-status-failed);
            }

            .outcome-icon--answered {
                color: var(--accent-color);
            }

            .outcome-icon--timeout {
                color: var(--color-ks-status-warning);
            }

            // Under the title, in line with it; keeps the line breaks the flow or the approver wrote.
            .approval-text,
            .approval-answer__value {
                white-space: pre-wrap;
            }

            .approval-text,
            .approval-answer {
                margin: 0.5rem 0 0.25rem 48px;
                color: var(--color-text-primary);
                overflow-wrap: anywhere;
            }

            // A Text answer can run to thousands of characters: three lines here, the rest in the tooltip.
            .approval-answer {
                display: -webkit-box;
                -webkit-line-clamp: 3;
                -webkit-box-orient: vertical;
                overflow: hidden;
            }

            .approval-answer + .approval-text {
                margin-top: 0.25rem;
            }

            .approval-answer__label {
                color: var(--color-text-secondary);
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

    /** The node's icon and colour in the flow editor; the outcome keeps its own colour on its icon. */
    protected readonly nodeIcon = NODE_ICONS[NodeType.HUMAN_APPROVAL];
    protected readonly nodeColor = NODE_COLORS[NodeType.HUMAN_APPROVAL];
    protected readonly outcomeIcons = OUTCOME_ICONS;
}

function requestedCard(data: ApprovalRequestedMessageData): ApprovalCard {
    return { outcome: null, title: 'Approval requested', answer: null, text: data.message };
}

function decidedCard(data: ApprovalDecidedMessageData): ApprovalCard {
    return { outcome: data.decision, title: decisionTitle(data), answer: answerLabel(data), text: data.comment };
}

function answerLabel({ answer, other_option_selected: otherSelected }: ApprovalDecidedMessageData): string | null {
    if (Array.isArray(answer)) {
        const items = otherSelected ? answer.map((text) => `Other: ${text}`) : answer;
        return items.join(' · ') || null;
    }
    return typeof answer === 'string' && answer ? answer : null;
}

function decisionTitle(data: ApprovalDecidedMessageData): string {
    switch (data.decision) {
        case 'approved':
            return `Approved by ${data.decided_by_display}`;
        case 'rejected':
            return `Rejected by ${data.decided_by_display}`;
        case 'answered':
            return `Answered by ${data.decided_by_display}`;
        case 'timeout':
            return 'Timed out';
    }
}
