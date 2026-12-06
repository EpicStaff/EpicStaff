import { Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { AppSvgIconComponent, HiddenItemLockComponent } from '@shared/components';

import { DispatchSubflowMessageData, GraphMessage } from '../../../../models/graph-session-message.model';
import { RuntimeNodeLabelPipe } from '../../../../pipes/runtime-node-label.pipe';

/** A Subflow node that started its flow as a separate session and did not wait for it. */
@Component({
    selector: 'app-subgraph-dispatch-message',
    imports: [RouterLink, AppSvgIconComponent, HiddenItemLockComponent, RuntimeNodeLabelPipe],
    template: `
        <div
            class="session-message dispatch-container"
            [class.dispatch-container--refused]="!data().started"
        >
            <div class="icon-container">
                <app-svg-icon
                    icon="hierarchy-2"
                    size="1.25rem"
                />
            </div>
            <h3>
                <span class="node-name">{{ message().name | runtimeNodeLabel }}</span>
                @if (subgraphName()) {
                    <span class="flow-name">{{ subgraphName() }}</span>
                }
                @if (data().started) {
                    Subflow dispatched
                } @else {
                    Subflow didn't start:
                    <span class="error-text">{{ data().error }}</span>
                }
                @if (data().child_session_id != null) {
                    →
                    @if (subgraphName()) {
                        <a
                            class="session-link"
                            [routerLink]="['/graph', data().subgraph_id, 'session', data().child_session_id]"
                        >
                            session #{{ data().child_session_id }}
                        </a>
                    } @else {
                        <span class="hidden-session">
                            session #{{ data().child_session_id }}
                            <app-hidden-item-lock kind="flow" />
                        </span>
                    }
                }
            </h3>
        </div>
    `,
    styles: [
        `
            .dispatch-container {
                display: flex;
                align-items: center;
                background-color: var(--color-nodes-background);
                border-radius: 8px;
                padding: 0.5rem 1rem;
                box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
                border-left: 4px solid var(--teal-500);
            }

            .dispatch-container--refused {
                border-left-color: var(--color-ks-status-failed);
            }

            .icon-container {
                width: 28px;
                height: 28px;
                border-radius: 50%;
                background-color: var(--teal-500);
                display: flex;
                align-items: center;
                justify-content: center;
                margin-right: 20px;
                flex-shrink: 0;

                app-svg-icon {
                    color: var(--gray-900);
                }
            }

            .dispatch-container--refused .icon-container {
                background-color: var(--color-ks-status-failed);
            }

            h3 {
                color: var(--gray-100);
                font-size: var(--text-body-medium-size);
                font-weight: var(--text-body-medium-weight);
                line-height: var(--text-body-medium-line-height);
                margin: 0;
            }

            .node-name {
                color: var(--teal-500);
                font-weight: var(--text-body-weight);
            }

            .flow-name {
                color: var(--gray-300);
                margin-left: 0.5rem;
            }

            .error-text {
                color: var(--color-ks-status-failed);
            }

            .session-link {
                color: var(--teal-500);
            }

            .hidden-session {
                display: inline-flex;
                align-items: center;
                gap: 0.25rem;
            }
        `,
    ],
})
export class SubgraphDispatchMessageComponent {
    readonly message = input.required<GraphMessage>();
    readonly subgraphName = input<string | null>(null);

    protected readonly data = computed(() => this.message().message_data as DispatchSubflowMessageData);
}
