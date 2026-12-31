import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GeminiRealtimeConfig } from '@shared/models';

import { AgentDefinition } from '../../../features/agent-definitions/models/agent-definition.model';
import { RealtimeAgentDefinition } from '../../../features/agent-definitions/models/realtime-agent-definition.model';
import { GeminiRealtimeConfigStorageService } from '../../../features/configure-models/services/llms/gemini-realtime-config-storage.service';
import { ConfigService } from '../../../services/config';
import { ChatHeaderComponent } from '../components/chats-content/chat/chat-header/chat-header.component';
import { ChatAgent } from '../models/chat-agent.model';
import { ChatsService } from './chats.service';
import { ConsoleService } from './console.service';

const GEMINI_MODEL = 'gemini-3.1-flash-live-preview';
const FALLBACK = 'Realtime Model not specified';

function chatAgent(id: number, realtime: Partial<RealtimeAgentDefinition>): ChatAgent {
    return {
        agent: { id, name: `Agent ${id}` } as AgentDefinition,
        realtime: {
            agent_definition: id,
            openai_config: null,
            elevenlabs_config: null,
            gemini_config: null,
            voice: '',
            wake_word: null,
            stop_prompt: null,
            language: null,
            voice_recognition_prompt: null,
            ...realtime,
        },
    };
}

function geminiConfig(id: number, customName: string): GeminiRealtimeConfig {
    return { id, custom_name: customName, model_name: GEMINI_MODEL } as GeminiRealtimeConfig;
}

describe('ChatsService header caption', () => {
    let http: HttpTestingController;
    let fixture: ComponentFixture<ChatHeaderComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            imports: [ChatHeaderComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/', isRealtimeEnabled: true } },
                { provide: ConsoleService, useValue: { isConversationConnected: () => false } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(ChatHeaderComponent);
    });

    // No request beyond those a test answers: the caption never loads a whole config list.
    afterEach(() => http.verify());

    function select(agent: ChatAgent): void {
        TestBed.inject(ChatsService).setSelectedChatAgent(agent);
        fixture.detectChanges();
    }

    function header(): string {
        fixture.detectChanges();
        return (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ').trim();
    }

    it.each([
        { given: 'a custom name', customName: 'Gemini voice', shown: 'Gemini voice', hidden: [GEMINI_MODEL, FALLBACK] },
        { given: 'no custom name', customName: '', shown: GEMINI_MODEL, hidden: [FALLBACK] },
    ])('loads only the agent’s Gemini config and shows its caption for $given', ({ customName, shown, hidden }) => {
        select(chatAgent(7, { gemini_config: 5 }));

        http.expectOne({ method: 'GET', url: '/api/gemini-realtime-configs/5/' }).flush(geminiConfig(5, customName));

        const text = header();
        expect(text).toContain(shown);
        for (const missing of hidden) expect(text).not.toContain(missing);
    });

    it('keeps the name of a config that is in the recycle bin, which its own endpoint answers 404 for', () => {
        select(chatAgent(7, { gemini_config: 5 }));
        http.expectOne('/api/gemini-realtime-configs/5/').flush(null, { status: 404, statusText: 'Not Found' });
        http.expectOne((request) => request.url === '/api/gemini-realtime-configs/recycle-bin/').flush({
            count: 1,
            next: null,
            previous: null,
            results: [{ id: 5, name: 'Front desk voice' }],
        });

        expect(header()).toContain('Front desk voice (in the recycle bin)');
    });

    it('shows the fallback caption, without loading anything, for an agent without a provider config', () => {
        select(chatAgent(7, {}));

        expect(header()).toContain(FALLBACK);
    });

    it('shows the last selected agent’s caption when an earlier agent’s config answers late', () => {
        select(chatAgent(1, { gemini_config: 5 }));
        const firstAgentLoad = http.expectOne('/api/gemini-realtime-configs/5/');
        select(chatAgent(2, { gemini_config: 6 }));
        http.expectOne('/api/gemini-realtime-configs/6/').flush(geminiConfig(6, 'Second agent voice'));

        // The first agent's config is renamed meanwhile; its stale answer must not undo the rename.
        TestBed.inject(GeminiRealtimeConfigStorageService)
            .updateConfig({ id: 5, custom_name: 'Renamed first voice' })
            .subscribe();
        http.expectOne({ method: 'PUT', url: '/api/gemini-realtime-configs/5/' }).flush(
            geminiConfig(5, 'Renamed first voice')
        );
        if (!firstAgentLoad.cancelled) firstAgentLoad.flush(geminiConfig(5, 'Stale first voice'));

        expect(header()).toContain('Second agent voice');
        select(chatAgent(1, { gemini_config: 5 }));
        const text = header();
        expect(text).toContain('Renamed first voice');
        expect(text).not.toContain('Stale first voice');
    });

    it('shows the new name after the agent’s config is renamed', () => {
        select(chatAgent(7, { gemini_config: 5 }));
        http.expectOne('/api/gemini-realtime-configs/5/').flush(geminiConfig(5, 'Gemini voice'));
        expect(header()).toContain('Gemini voice');

        TestBed.inject(GeminiRealtimeConfigStorageService)
            .updateConfig({ id: 5, custom_name: 'Front desk voice' })
            .subscribe();
        http.expectOne({ method: 'PUT', url: '/api/gemini-realtime-configs/5/' }).flush(
            geminiConfig(5, 'Front desk voice')
        );

        const text = header();
        expect(text).toContain('Front desk voice');
        expect(text).not.toContain('Gemini voice');
    });
});
