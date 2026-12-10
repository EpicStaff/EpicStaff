import { computed, Injectable, signal } from '@angular/core';

import { ChatAgent, chatAgentRealtimeConfigId, chatAgentTitle, ChatAgentVM } from '../models/chat-agent.model';

@Injectable({
    providedIn: 'root',
})
export class ChatsService {
    private selectedChatAgent = signal<ChatAgent | null>(null);

    readonly selectedChatAgent$ = computed(() => this.selectedChatAgent());

    readonly selectedAgentVM$ = computed<ChatAgentVM | null>(() => {
        const sel = this.selectedChatAgent();
        if (!sel) return null;

        // TODO: fill the names from the active provider config (custom_name, else model_name); until then the
        // header says "Realtime Model not specified".
        return {
            id: sel.agent.id,
            title: chatAgentTitle(sel),
            realtimeConfigId: chatAgentRealtimeConfigId(sel),
            modelName: null,
            customName: null,
        };
    });

    setSelectedChatAgent(agent: ChatAgent | null): void {
        this.selectedChatAgent.set(agent);
    }
}
