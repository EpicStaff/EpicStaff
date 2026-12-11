import { computed, inject, Injectable, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, EMPTY, Observable, Subject, switchMap } from 'rxjs';

import {
    activeRealtimeConfig,
    RealtimeProvider,
} from '../../../features/agent-definitions/utils/realtime-provider.util';
import { ElevenLabsRealtimeConfigStorageService } from '../../../features/configure-models/services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../../features/configure-models/services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../../features/configure-models/services/llms/openai-realtime-config-storage.service';
import { ChatAgent, chatAgentTitle, ChatAgentVM } from '../models/chat-agent.model';

const NO_REALTIME_MODEL_CAPTION = 'Realtime Model not specified';

type RealtimeConfigStorage =
    | OpenAIRealtimeConfigStorageService
    | ElevenLabsRealtimeConfigStorageService
    | GeminiRealtimeConfigStorageService;

/** The provider config an agent uses. Config ids are per provider, so the storage is part of the key. */
interface ActiveConfigReference {
    storage: RealtimeConfigStorage;
    configId: number;
}

@Injectable({
    providedIn: 'root',
})
export class ChatsService {
    private selectedChatAgent = signal<ChatAgent | null>(null);

    readonly selectedChatAgent$ = computed(() => this.selectedChatAgent());

    readonly selectedAgentVM$ = computed<ChatAgentVM | null>(() => {
        const selected = this.selectedChatAgent();
        if (!selected) return null;

        return {
            id: selected.agent.id,
            title: chatAgentTitle(selected),
            caption: this.captionFor(selected),
        };
    });

    private readonly openaiStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly configLoads = new Subject<ActiveConfigReference | null>();

    constructor() {
        // The loaded config lands in its storage's cache, which the caption reads. switchMap drops the load
        // for an agent that is no longer selected.
        this.configLoads
            .pipe(
                switchMap((reference) => (reference ? this.loadConfig(reference) : EMPTY)),
                takeUntilDestroyed()
            )
            .subscribe();
    }

    setSelectedChatAgent(agent: ChatAgent | null): void {
        this.selectedChatAgent.set(agent);
        this.configLoads.next(agent ? this.activeConfigReference(agent) : null);
    }

    /**
     * The active provider config's custom name, else its model name, read from that provider's config storage.
     * Null while the config loads, and stays null when it could not be loaded, so the fallback text shows only
     * for an agent that has no provider config at all.
     */
    private captionFor(agent: ChatAgent): string | null {
        const reference = this.activeConfigReference(agent);
        if (!reference) return NO_REALTIME_MODEL_CAPTION;

        const config = reference.storage.configs().find((candidate) => candidate.id === reference.configId);
        if (!config) return null;
        return config.custom_name || config.model_name || null;
    }

    /** Loads the config into its storage's cache; a failed load leaves the cache, and so the caption, as it was. */
    private loadConfig(reference: ActiveConfigReference): Observable<unknown> {
        const load: Observable<unknown> = reference.storage.getConfig(reference.configId);
        return load.pipe(catchError(() => EMPTY));
    }

    private activeConfigReference(agent: ChatAgent): ActiveConfigReference | null {
        const active = activeRealtimeConfig(agent.realtime);
        return active ? { storage: this.storageFor(active.provider), configId: active.configId } : null;
    }

    private storageFor(provider: RealtimeProvider): RealtimeConfigStorage {
        const storages: Record<RealtimeProvider, RealtimeConfigStorage> = {
            openai: this.openaiStorage,
            elevenlabs: this.elevenLabsStorage,
            gemini: this.geminiStorage,
        };
        return storages[provider];
    }
}
