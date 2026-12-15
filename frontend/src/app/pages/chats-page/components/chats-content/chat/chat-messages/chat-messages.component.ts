import { CommonModule } from '@angular/common';
import {
    afterRenderEffect,
    ChangeDetectionStrategy,
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    input,
    signal,
} from '@angular/core';
import { AppSvgIconComponent, JsonViewerComponent } from '@shared/components';
import { knownZone } from '@shared/utils';
import { MarkdownComponent } from 'ngx-markdown';

import { UserPreferencesService } from '../../../../../../services/auth/user-preferences.service';
import type { ItemType } from '../../../../libs/openai/client';
import { ChatsService } from '../../../../services/chats.service';
import { ConsoleService } from '../../../../services/console.service';
import { HasToolOutputPipe } from './has-tool-output.pipe';

export interface GroupedMessage {
    role: string | undefined;
    ids: string[];
    items: ItemType[];
    timestamp?: string;
    groupId?: string; // Added for trackBy
}

/** Within this distance of the bottom the list counts as pinned and follows new output. */
const PINNED_TO_BOTTOM_THRESHOLD_PX = 100;
/** Room under the last message when nothing floats over the list. */
const MINIMUM_BOTTOM_INSET_PX = 48;

@Component({
    selector: 'app-chat-messages',
    imports: [CommonModule, MarkdownComponent, JsonViewerComponent, HasToolOutputPipe, AppSvgIconComponent],
    templateUrl: './chat-messages.component.html',
    styleUrls: ['./chat-messages.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: {
        '[style.padding-bottom.px]': 'bottomPadding()',
        '(scroll)': 'onScroll()',
    },
})
export class ChatMessagesComponent {
    /** Height in px of what floats over the bottom of the list (the controls bar); kept clear under the last message. */
    readonly bottomInset = input(0);

    // Get the conversation items directly from the ConsoleService
    conversationItems = computed(() => this.consoleService.items());
    protected readonly bottomPadding = computed(() => Math.max(this.bottomInset(), MINIMUM_BOTTOM_INSET_PX));

    // Track expanded/collapsed state of tool responses
    expandedResponses = signal<Record<string, boolean>>({});

    // Track expanded/collapsed state of tool arguments
    expandedArguments = signal<Record<string, boolean>>({});

    // Track tool output status
    toolOutputReceived = signal<Record<string, boolean>>({});

    // Compute the grouped messages based on the items
    groupedMessages = computed(() => {
        const items = this.conversationItems();
        if (!items || items.length === 0) return [];

        // Group messages by role and consecutive occurrences
        const groups: GroupedMessage[] = [];
        let currentGroup: GroupedMessage | null = null;

        for (const item of items) {
            // If first item or different role from previous, create a new group
            if (!currentGroup || currentGroup.role !== item.role) {
                if (currentGroup) {
                    // Generate a unique groupId based on the first message id
                    currentGroup.groupId = `group-${currentGroup.ids[0]}`;
                    groups.push(currentGroup);
                }

                // Use timestamp from item metadata or current time as fallback
                const timestamp = this.getTimestampFromItem(item);

                currentGroup = {
                    role: item.role,
                    ids: [item.id],
                    items: [item],
                    timestamp: this.formatTime(timestamp),
                };
            } else {
                // Add to current group
                currentGroup.ids.push(item.id);
                currentGroup.items.push(item);
                // Update timestamp to the latest message
                const timestamp = this.getTimestampFromItem(item);
                currentGroup.timestamp = this.formatTime(timestamp);
            }
        }

        // Add the last group if it exists
        if (currentGroup) {
            // Generate a unique groupId for the last group
            currentGroup.groupId = `group-${currentGroup.ids[0]}`;
            groups.push(currentGroup);
        }

        return groups;
    });

    // A message the user sends is always brought into view; the agent's output only while the user stays near the
    // bottom, so reading an earlier message is not interrupted.
    private readonly followNewItems = afterRenderEffect(() => {
        const items = this.consoleService.items();
        const appendedItems = items.slice(this.renderedItemCount);
        this.renderedItemCount = items.length;

        if (appendedItems.some((item) => item.role === 'user') || this.isPinnedToBottom) {
            this.scrollToBottom();
        }
    });

    // The controls bar grows (text field, wake-word hint) over the list: keep the last message in view if it was.
    private readonly followBottomInset = afterRenderEffect(() => {
        this.bottomInset();
        if (this.isPinnedToBottom) this.scrollToBottom();
    });

    readonly consoleService = inject(ConsoleService);
    readonly chatsService = inject(ChatsService);

    private previousItemCount = 0;
    private renderedItemCount = 0;
    // Taken from the last scroll event: once new content renders, the distance to the bottom has already grown.
    private isPinnedToBottom = true;
    private readonly displayZone = inject(UserPreferencesService).displayZone;
    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

    constructor() {
        effect(() => {
            const currentItems = this.consoleService.items();

            // Check if new items were added
            if (currentItems.length > this.previousItemCount) {
                // Log only the new items
                for (let i = this.previousItemCount; i < currentItems.length; i++) {
                    // Track tool output pairs to manage loading indicator
                    if (currentItems[i].type === 'function_call_output') {
                        // If we get a function output, mark it as received
                        this.toolOutputReceived.update((current) => ({
                            ...current,
                            [currentItems[i].id]: true,
                        }));
                    }
                }
                // Update the previous count
                this.previousItemCount = currentItems.length;
            }
        });
    }

    get agentTitle(): string | null {
        return this.chatsService.selectedAgentVM$()?.title ?? null;
    }

    protected onScroll(): void {
        const distanceToBottom = this.host.scrollHeight - this.host.scrollTop - this.host.clientHeight;
        this.isPinnedToBottom = distanceToBottom <= PINNED_TO_BOTTOM_THRESHOLD_PX;
    }

    private scrollToBottom(): void {
        // Already at the bottom, the browser fires no scroll event to say so.
        this.isPinnedToBottom = true;
        this.host.scrollTo({ top: this.host.scrollHeight });
    }

    // Helper to safely get a timestamp from an item
    private getTimestampFromItem(item: ItemType): Date {
        // Try to get the timestamp from various possible properties
        const timestampStr =
            (item as unknown as Record<string, unknown>)['created_at'] ||
            (item as unknown as Record<string, unknown>)['timestamp'] ||
            (item as unknown as Record<string, unknown>)['created'];

        if (typeof timestampStr === 'string' || typeof timestampStr === 'number') {
            return new Date(timestampStr);
        }
        return new Date();
    }

    public getDisplayUserText(item: ItemType): string {
        if (!item.formatted) return '(...)';

        const { transcript, audio, text } = item.formatted;

        if (audio?.length && (transcript === ' ' || transcript === '\n')) {
            return '[inaudible]';
        }

        if (transcript) {
            return transcript;
        }

        if (audio?.length) {
            return '(awaiting transcript)';
        }

        return text || '(...)';
    }

    public getAssistantText(item: ItemType): string {
        if (!item.formatted) return '(...)';

        if (item.formatted.transcript) {
            return item.formatted.transcript;
        }

        if (item.formatted.text) {
            return item.formatted.text;
        }

        return '(truncated)';
    }

    // Helper method to get formatted timestamp
    formatTime(timestamp?: Date): string {
        if (!timestamp) return '';
        return timestamp.toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
            hour12: false,
            timeZone: knownZone(this.displayZone()),
        });
    }

    // Toggle the expanded/collapsed state for a tool response
    toggleResponseVisibility(itemId: string): void {
        this.expandedResponses.update((current) => {
            const newState = { ...current };
            newState[itemId] = !current[itemId];
            return newState;
        });
    }

    // Check if a tool response is expanded
    isResponseExpanded(itemId: string): boolean {
        return !!this.expandedResponses()[itemId];
    }

    // Toggle the expanded/collapsed state for tool arguments
    toggleArgumentsVisibility(itemId: string): void {
        this.expandedArguments.update((current) => {
            const newState = { ...current };
            newState[itemId] = !current[itemId];
            return newState;
        });
    }

    // Check if tool arguments are expanded
    isArgumentsExpanded(itemId: string): boolean {
        return !!this.expandedArguments()[itemId];
    }

    // Check if tool has received output
    hasToolOutput(itemId: string): boolean {
        return !!this.toolOutputReceived()[itemId];
    }

    // Parse JSON from string
    getParsedJson(text: string | undefined): unknown {
        if (!text) return {};

        try {
            return JSON.parse(text);
        } catch {
            // If parsing fails, return the string as is in an object
            return { value: text };
        }
    }

    // TrackBy function for message groups to improve performance
    trackByGroupId(index: number, group: GroupedMessage): string {
        return group.groupId || `fallback-group-${index}`;
    }

    // TrackBy function for message items to improve performance
    trackByItemId(index: number, item: ItemType): string {
        return item.id || `fallback-item-${index}`;
    }
}
