import { CommonModule } from '@angular/common';
import { ChangeDetectionStrategy, Component, Input } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import {
    ClassificationPromptMessageData,
    ClassificationTokenUsage,
    ConditionGroupManipulationMessageData,
    ConditionGroupMessageData,
    GraphMessage,
    MessageType,
} from '../../../../models/graph-session-message.model';
import { formatLlmFallback } from '../../helper_functions/llm-fallback';

@Component({
    selector: 'app-classification-dt-message',
    imports: [CommonModule, AppSvgIconComponent, MatTooltipModule],
    template: `
        <!-- Condition Group -->
        @if (isConditionGroup()) {
            <div
                class="session-message dt-flow-container"
                [ngClass]="conditionResultClass()"
            >
                <div
                    class="dt-header"
                    (click)="toggleMessage()"
                >
                    <div class="play-arrow">
                        <app-svg-icon
                            [icon]="isMessageExpanded ? 'caret-down-filled' : 'caret-right-filled'"
                            size="1.1rem"
                        />
                    </div>
                    <div
                        class="icon-container"
                        [ngClass]="conditionResultClass()"
                    >
                        <app-svg-icon
                            [icon]="conditionResultIcon()"
                            size="1.25rem"
                        />
                    </div>
                    <div class="header-text">
                        <h3>
                            <button
                                type="button"
                                class="message-toggle"
                                [attr.aria-expanded]="isMessageExpanded"
                            >
                                {{ getConditionData()?.group_name }}
                            </button>
                        </h3>
                        <span
                            class="badge"
                            [ngClass]="conditionResultClass()"
                        >
                            {{ getConditionData()?.result ? 'Matched' : 'Not matched' }}
                        </span>
                    </div>
                </div>

                <div
                    class="collapsible-content grid-collapsible"
                    [class.expanded]="isMessageExpanded"
                    [inert]="!isMessageExpanded"
                >
                    <div class="dt-content">
                        @if (getConditionData()?.expression) {
                            <div class="detail-row">
                                <span class="detail-label">Expression</span>
                                <code class="detail-value code">{{ getConditionData()?.expression }}</code>
                            </div>
                        } @else {
                            <div class="detail-row">
                                <span class="detail-label">Expression</span>
                                <span class="detail-value muted">(always true)</span>
                            </div>
                        }
                    </div>
                </div>
            </div>
        }

        <!-- Classification Prompt -->
        @if (isClassificationPrompt()) {
            <div class="session-message dt-flow-container prompt-container">
                <div
                    class="dt-header"
                    (click)="toggleMessage()"
                >
                    <div class="play-arrow">
                        <app-svg-icon
                            [icon]="isMessageExpanded ? 'caret-down-filled' : 'caret-right-filled'"
                            size="1.1rem"
                        />
                    </div>
                    <div class="icon-container prompt-icon">
                        <app-svg-icon
                            icon="brain"
                            size="1.25rem"
                        />
                    </div>
                    <div class="header-text">
                        <h3>
                            <button
                                type="button"
                                class="message-toggle"
                                [attr.aria-expanded]="isMessageExpanded"
                            >
                                {{ isDecisionModel() ? 'Decision model' : 'LLM Classification' }}
                            </button>
                        </h3>
                        <span class="badge prompt-badge">{{ getPromptData()?.prompt_id }}</span>
                    </div>
                </div>

                @if (providerLine(); as line) {
                    <div class="provider-line">{{ line }}</div>
                }
                @for (notice of llmNotices(); track $index) {
                    <div class="llm-notice">{{ notice }}</div>
                }

                <div
                    class="collapsible-content grid-collapsible"
                    [class.expanded]="isMessageExpanded"
                    [inert]="!isMessageExpanded"
                >
                    <div class="dt-content">
                        <!-- Prompt Text -->
                        <div class="detail-section">
                            <button
                                type="button"
                                class="section-heading"
                                [attr.aria-expanded]="isPromptExpanded"
                                (click)="toggleSection('prompt'); $event.stopPropagation()"
                            >
                                <app-svg-icon
                                    [icon]="isPromptExpanded ? 'caret-down-filled' : 'caret-right-filled'"
                                    size="1.1rem"
                                />
                                {{ isDecisionModel() ? 'State sent' : 'Prompt' }}
                            </button>
                            <div
                                class="collapsible-content grid-collapsible"
                                [class.expanded]="isPromptExpanded"
                                [inert]="!isPromptExpanded"
                            >
                                <div class="collapsible-inner">
                                    <pre class="code-block">{{ getPromptData()?.prompt_text }}</pre>
                                </div>
                            </div>
                        </div>

                        <!-- Raw Response -->
                        <div class="detail-section">
                            <button
                                type="button"
                                class="section-heading"
                                [attr.aria-expanded]="isResponseExpanded"
                                (click)="toggleSection('response'); $event.stopPropagation()"
                            >
                                <app-svg-icon
                                    [icon]="isResponseExpanded ? 'caret-down-filled' : 'caret-right-filled'"
                                    size="1.1rem"
                                />
                                Raw Response
                            </button>
                            <div
                                class="collapsible-content grid-collapsible"
                                [class.expanded]="isResponseExpanded"
                                [inert]="!isResponseExpanded"
                            >
                                <div class="collapsible-inner">
                                    <pre class="code-block">{{ getPromptData()?.raw_response }}</pre>
                                </div>
                            </div>
                        </div>

                        <!-- Result Variable -->
                        <div class="detail-row">
                            <span class="detail-label">Result stored in</span>
                            <code class="detail-value code">{{ getPromptData()?.result_variable }}</code>
                        </div>

                        <!-- Usage -->
                        @if (usage) {
                            <div class="detail-row">
                                <span class="detail-label">Tokens</span>
                                <span class="detail-value">
                                    {{ usage.total_tokens || 0 }}
                                    @if (usage.prompt_tokens || usage.completion_tokens) {
                                        <span class="usage-breakdown">
                                            prompt {{ usage.prompt_tokens || 0 }} · completion
                                            {{ usage.completion_tokens || 0 }}
                                        </span>
                                    }
                                </span>
                            </div>
                            @if (usage.cached_prompt_tokens && usage.cached_prompt_tokens > 0) {
                                <div class="detail-row">
                                    <span
                                        class="detail-label"
                                        matTooltip="Subset of prompt tokens — not added to the total."
                                        >Cached tokens</span
                                    >
                                    <span class="detail-value">
                                        {{ usage.cached_prompt_tokens }}
                                        <span class="usage-breakdown">included in prompt tokens</span>
                                    </span>
                                </div>
                            }
                            @if (usage.total_cost_usd !== undefined && usage.total_cost_usd !== null) {
                                <div class="detail-row">
                                    <span class="detail-label">Cost</span>
                                    <span class="detail-value">{{ formatCost(usage.total_cost_usd) }}</span>
                                </div>
                            }
                        }
                    </div>
                </div>
            </div>
        }

        <!-- Condition Group Manipulation -->
        @if (isManipulation()) {
            <div class="session-message dt-flow-container manipulation-container">
                <div
                    class="dt-header"
                    (click)="toggleMessage()"
                >
                    <div class="play-arrow">
                        <app-svg-icon
                            [icon]="isMessageExpanded ? 'caret-down-filled' : 'caret-right-filled'"
                            size="1.1rem"
                        />
                    </div>
                    <div class="icon-container manipulation-icon">
                        <app-svg-icon
                            icon="variable"
                            size="1.25rem"
                        />
                    </div>
                    <div class="header-text">
                        <h3>
                            <button
                                type="button"
                                class="message-toggle"
                                [attr.aria-expanded]="isMessageExpanded"
                            >
                                Manipulation
                            </button>
                        </h3>
                        <span class="badge manipulation-badge">{{ getManipulationData()?.group_name }}</span>
                    </div>
                </div>

                <div
                    class="collapsible-content grid-collapsible"
                    [class.expanded]="isMessageExpanded"
                    [inert]="!isMessageExpanded"
                >
                    <div class="dt-content">
                        <pre class="code-block">{{ getManipulationDisplay() | json }}</pre>
                    </div>
                </div>
            </div>
        }
    `,
    changeDetection: ChangeDetectionStrategy.Eager,
    styles: [
        `
            // The title is the button that folds the message; drawn as the plain title it was. The header row keeps
            // its own click, which this button's click reaches.
            .message-toggle {
                padding: 0;
                border: none;
                background: none;
                color: inherit;
                font: inherit;
                text-align: left;
                cursor: inherit;
            }

            .dt-flow-container {
                background-color: var(--color-nodes-background);
                border-radius: 8px;
                padding: 0.5rem 1rem;
                box-shadow: 0 4px 12px var(--black-alpha-15);
                border-left: 4px solid var(--violet-400);
            }

            .dt-flow-container.matched {
                --condition-result-color: var(--emerald-400);
                border-left-color: var(--condition-result-color);
            }

            .dt-flow-container.not-matched {
                --condition-result-color: var(--gray-570);
                border-left-color: var(--condition-result-color);
            }

            .prompt-container {
                border-left-color: var(--amber-620);
            }

            .manipulation-container {
                border-left-color: var(--emerald-300);
            }

            .dt-header {
                display: flex;
                align-items: center;
                cursor: pointer;
                user-select: none;
            }

            .play-arrow {
                width: 1.1rem;
                margin-right: 8px;
                display: flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;

                app-svg-icon {
                    color: var(--condition-result-color);
                }
            }

            .prompt-container .play-arrow app-svg-icon {
                color: var(--amber-620);
            }

            .manipulation-container .play-arrow app-svg-icon {
                color: var(--emerald-300);
            }

            .icon-container {
                width: 28px;
                height: 28px;
                border-radius: 50%;
                background-color: var(--violet-400);
                display: flex;
                align-items: center;
                justify-content: center;
                margin-right: 20px;
                flex-shrink: 0;

                app-svg-icon {
                    color: var(--gray-900);
                }
            }

            .icon-container.matched {
                background-color: var(--condition-result-color);
            }

            .icon-container.not-matched {
                background-color: var(--condition-result-color);
            }

            .prompt-icon {
                background-color: var(--amber-620);
            }

            .manipulation-icon {
                background-color: var(--emerald-300);
            }

            .header-text {
                display: flex;
                align-items: center;
                gap: 12px;
                flex-wrap: wrap;
            }

            h3 {
                color: var(--gray-100);
                font-size: var(--text-body-medium-size);
                font-weight: var(--text-body-medium-weight);
                line-height: var(--text-body-medium-line-height);
                margin: 0;
            }

            .badge {
                font-size: var(--text-body-small-large-size);
                padding: 2px 10px;
                border-radius: 12px;
                font-weight: var(--text-body-small-large-weight);
            }

            .badge.matched {
                background-color: var(--emerald-400-alpha-15);
                color: var(--condition-result-color);
            }

            .badge.not-matched {
                background-color: var(--gray-570-alpha-15);
                color: var(--slate-460);
            }

            .prompt-badge {
                background-color: var(--amber-620-alpha-15);
                color: var(--amber-620);
            }

            .provider-line {
                padding-left: 4.5rem;
                color: var(--gray-400);
                font-size: 0.875rem;
            }

            // Same look as the agent's fallback notices in app-node-stream-message.
            .llm-notice {
                padding-left: 4.5rem;
                margin-top: 0.4rem;
                color: var(--gray-500);
                font-size: var(--text-body-size);
                font-weight: var(--text-body-weight);
                line-height: var(--text-body-line-height);
            }

            .manipulation-badge {
                background-color: var(--emerald-300-alpha-15);
                color: var(--emerald-300);
            }

            .dt-content {
                padding-left: 4.5rem;
                overflow: hidden;
            }

            .dt-content > :first-child {
                margin-top: 1rem;
            }

            .detail-row {
                display: flex;
                align-items: baseline;
                gap: 12px;
                margin-bottom: 0.5rem;
            }

            .detail-label {
                color: var(--gray-400);
                font-size: 0.875rem;
                font-weight: 500;
                min-width: 120px;
                flex-shrink: 0;
            }

            .detail-value {
                color: var(--gray-200);
                font-size: 0.875rem;
            }

            .detail-value.code {
                font-family: 'JetBrains Mono', 'Fira Code', monospace;
                background-color: var(--gray-800);
                padding: 2px 8px;
                border-radius: 4px;
                border: 1px solid var(--gray-750);
            }

            .detail-value.muted {
                color: var(--gray-500);
                font-style: italic;
            }

            .usage-breakdown {
                color: var(--gray-500);
                font-size: 0.8rem;
                margin-left: 8px;
            }

            .detail-section {
                margin-bottom: 0.75rem;
            }

            // The button that folds its section, drawn as the heading row it was.
            .section-heading {
                width: 100%;
                padding: 0;
                border: none;
                background: none;
                font-family: inherit;
                text-align: left;
                font-size: var(--text-body-medium-size);
                font-weight: var(--text-body-medium-weight);
                line-height: var(--text-body-medium-line-height);
                color: var(--gray-300);
                margin-bottom: 0.5rem;
                cursor: pointer;
                user-select: none;
                display: flex;
                align-items: center;
            }

            // Drawn inside: the collapsible content around clips it.
            .section-heading:focus-visible {
                outline-offset: -2px;
            }

            .section-heading app-svg-icon {
                margin-right: 8px;
                color: var(--amber-620);
                margin-left: -3px;
            }

            .code-block {
                background-color: var(--gray-800);
                border: 1px solid var(--gray-750);
                border-radius: 8px;
                padding: 1rem;
                color: var(--gray-200);
                white-space: pre-wrap;
                word-break: break-word;
                font-family: 'JetBrains Mono', 'Fira Code', monospace;
                font-size: 0.875rem;
                margin: 0 0 0 23px;
                max-height: 300px;
                overflow-y: auto;
            }

            .collapsible-content {
                overflow: hidden;
                position: relative;
            }
        `,
    ],
})
export class ClassificationDtMessageComponent {
    @Input() message!: GraphMessage;

    isMessageExpanded = false;
    isPromptExpanded = true;
    isResponseExpanded = true;

    isConditionGroup(): boolean {
        return this.message.message_data?.message_type === MessageType.CONDITION_GROUP;
    }

    isClassificationPrompt(): boolean {
        return this.message.message_data?.message_type === MessageType.CLASSIFICATION_PROMPT;
    }

    isManipulation(): boolean {
        return this.message.message_data?.message_type === MessageType.CONDITION_GROUP_MANIPULATION;
    }

    getConditionData(): ConditionGroupMessageData | null {
        if (this.isConditionGroup()) {
            return this.message.message_data as ConditionGroupMessageData;
        }
        return null;
    }

    getPromptData(): ClassificationPromptMessageData | null {
        if (this.isClassificationPrompt()) {
            return this.message.message_data as ClassificationPromptMessageData;
        }
        return null;
    }

    isDecisionModel(): boolean {
        return !!this.getPromptData()?.provider;
    }

    providerLine(): string | null {
        const data = this.getPromptData();
        if (data?.provider) {
            return data.model_version ? `${data.provider} · ${data.model_version}` : data.provider;
        }
        const llmConfig = data?.llm_config;
        if (!llmConfig) return null;
        return llmConfig.config_name ? `${llmConfig.config_name} · ${llmConfig.model}` : llmConfig.model;
    }

    llmNotices(): string[] {
        const data = this.getPromptData();
        const notices: string[] = [];
        if (data?.fallback && data.llm_config) {
            notices.push(
                formatLlmFallback({
                    primary: data.fallback.primary,
                    fallback: data.llm_config,
                    error_type: data.fallback.error_type,
                })
            );
        }
        if (data?.fallback_warning) notices.push(data.fallback_warning);
        return notices;
    }

    get usage(): ClassificationTokenUsage | null {
        return this.getPromptData()?.usage ?? null;
    }

    getManipulationData(): ConditionGroupManipulationMessageData | null {
        if (this.isManipulation()) {
            return this.message.message_data as ConditionGroupManipulationMessageData;
        }
        return null;
    }

    getManipulationDisplay(): unknown {
        const data = this.getManipulationData();
        if (!data) return null;
        if (data.changed_variables && Object.keys(data.changed_variables).length > 0) {
            return data.changed_variables;
        }
        return data.state?.['variables'] ?? data.state;
    }

    conditionResultClass(): string {
        return this.getConditionData()?.result ? 'matched' : 'not-matched';
    }

    conditionResultIcon(): string {
        return this.getConditionData()?.result ? 'check' : 'x';
    }

    toggleMessage(): void {
        this.isMessageExpanded = !this.isMessageExpanded;
    }

    toggleSection(section: 'prompt' | 'response'): void {
        if (section === 'prompt') {
            this.isPromptExpanded = !this.isPromptExpanded;
        } else if (section === 'response') {
            this.isResponseExpanded = !this.isResponseExpanded;
        }
    }

    formatCost(cost: number): string {
        if (!Number.isFinite(cost)) return '—';
        const formatted = new Intl.NumberFormat('en-US', {
            minimumFractionDigits: 2,
            maximumFractionDigits: 20,
        }).format(cost);
        return `$${formatted}`;
    }
}
