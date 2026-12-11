import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import type { Mock } from 'vitest';

import { AgentDefinition } from '../../../features/agent-definitions/models/agent-definition.model';
import { AuthService } from '../../../services/auth/auth.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { ChatAgent } from '../models/chat-agent.model';
import { ChatsService } from './chats.service';
import { ConnectionResult, ConsoleService } from './console.service';
import { WavStreamPlayerService } from './wav-player.service';
import { WavRecorderService } from './wav-recorder.service';

/** Stands in for the browser's WebSocket to the realtime service: it opens at once and records every event sent. */
class FakeRealtimeSocket {
    static last: FakeRealtimeSocket | null = null;

    readonly sent: Record<string, unknown>[] = [];

    private readonly listeners = new Map<string, ((event: unknown) => void)[]>();

    constructor(readonly url: string) {
        FakeRealtimeSocket.last = this;
        setTimeout(() => this.emit('open', {}));
    }

    addEventListener(type: string, listener: (event: unknown) => void): void {
        this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
    }

    removeEventListener(type: string, listener: (event: unknown) => void): void {
        this.listeners.set(
            type,
            (this.listeners.get(type) ?? []).filter((registered) => registered !== listener)
        );
    }

    send(data: string): void {
        this.sent.push(JSON.parse(data));
    }

    close(): void {}

    /** Delivers an event from the realtime service to the browser. */
    serverSends(event: object): void {
        this.emit('message', { data: JSON.stringify(event) });
    }

    private emit(type: string, event: unknown): void {
        (this.listeners.get(type) ?? []).forEach((listener) => listener(event));
    }
}

/** An agent with a realtime config; the console reads only its id and its realtime configs. */
const AGENT: ChatAgent = {
    agent: { id: 7, name: 'Concierge' } as AgentDefinition,
    realtime: {
        agent_definition: 7,
        openai_config: 4,
        elevenlabs_config: null,
        gemini_config: null,
        voice: 'verse',
        wake_word: null,
        stop_prompt: null,
        language: null,
        voice_recognition_prompt: null,
    },
};

describe('ConsoleService', () => {
    let http: HttpTestingController;
    let service: ConsoleService;
    let toast: { error: Mock; warning: Mock };

    beforeEach(() => {
        toast = { error: vi.fn(), warning: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/', realtimeApiUrl: 'ws://realtime' } },
                { provide: ChatsService, useValue: { selectedChatAgent$: signal<ChatAgent | null>(AGENT) } },
                { provide: ToastService, useValue: toast },
                { provide: AuthService, useValue: { getAccessToken: () => null } },
                { provide: WavRecorderService, useValue: { stopRecording: vi.fn(() => Promise.resolve()) } },
                { provide: WavStreamPlayerService, useValue: {} },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        service = TestBed.inject(ConsoleService);
        // The service logs every failed connection; keep the test output clean.
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
    });

    afterEach(() => {
        http.verify();
        vi.restoreAllMocks();
    });

    it('sends the agent id and shows the envelope message of a refused start', () => {
        let result: ConnectionResult | undefined;
        service.connectConversation().subscribe((answer) => (result = answer));
        const request = http.expectOne('/api/init-realtime/');
        expect(request.request.body).toEqual({ agent_definition_id: 7 });

        request.flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'plugin_suspended',
                        detail: 'This run uses resources of the plugin "Weather", which is suspended in this organization.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 409, statusText: 'Conflict' }
        );

        expect(toast.error).toHaveBeenCalledWith(
            'This run uses resources of the plugin "Weather", which is suspended in this organization.'
        );
        expect(result?.success).toBe(false);
    });
});

describe('ConsoleService text-only start', () => {
    let http: HttpTestingController;
    let service: ConsoleService;
    let recorder: WavRecorderService;
    let getUserMedia: Mock;

    beforeEach(() => {
        vi.stubGlobal('WebSocket', FakeRealtimeSocket);
        // A browser that refuses the microphone: any call to it is a permission prompt the user would see.
        getUserMedia = vi.fn(() => Promise.reject(new DOMException('Permission denied', 'NotAllowedError')));
        Object.defineProperty(navigator, 'mediaDevices', {
            configurable: true,
            value: { getUserMedia, enumerateDevices: () => Promise.resolve([]), addEventListener: () => undefined },
        });
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: ConfigService,
                    useValue: { apiUrl: '/api/', realtimeApiUrl: 'ws://realtime', isRealtimeEnabled: true },
                },
                { provide: ChatsService, useValue: { selectedChatAgent$: signal<ChatAgent | null>(AGENT) } },
                { provide: ToastService, useValue: { error: vi.fn(), warning: vi.fn() } },
                { provide: AuthService, useValue: { getAccessToken: () => null } },
                {
                    provide: WavStreamPlayerService,
                    useValue: { connect: () => Promise.resolve(true), interrupt: () => Promise.resolve(null) },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        service = TestBed.inject(ConsoleService);
        recorder = TestBed.inject(WavRecorderService);
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
    });

    afterEach(async () => {
        await service.disconnectConversation();
        http.verify();
        FakeRealtimeSocket.last = null;
        delete (navigator as { mediaDevices?: unknown }).mediaDevices;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it('connects the agent without ever asking for the microphone', async () => {
        // The start behind the chat's "Start Typing" button.
        const result = firstValueFrom(service.connectConversation({ audio: false }));
        const request = http.expectOne({ method: 'POST', url: '/api/init-realtime/' });
        expect(request.request.body).toEqual({ agent_definition_id: 7 });
        request.flush({ connection_key: 'key-1' });

        expect((await result).success).toBe(true);
        expect(FakeRealtimeSocket.last?.url).toContain('connection_key=key-1');
        expect(service.isClientConnected()).toBe(true);
        expect(getUserMedia).not.toHaveBeenCalled();
        expect(recorder.isRecording()).toBe(false);
    });

    it.each([{ mode: 'listen' as const }, { mode: 'conversation' as const }, { mode: null }])(
        'sends typed text in $mode mode as the item alone',
        async ({ mode }) => {
            const result = firstValueFrom(service.connectConversation({ audio: false }));
            http.expectOne({ method: 'POST', url: '/api/init-realtime/' }).flush({ connection_key: 'key-1' });
            await result;
            const socket = FakeRealtimeSocket.last!;
            if (mode) {
                socket.serverSends({ type: 'chat_mode.updated', mode, wake_word: mode === 'listen' ? 'Jarvis' : null });
            }
            socket.sent.length = 0;

            expect(await service.sendTextMessage('what time is it')).toBe(true);

            // The realtime service requests the response to typed text itself; a second request would be refused.
            expect(socket.sent.map((event) => event['type'])).toEqual(['conversation.item.create']);
            expect(socket.sent[0]['item']).toEqual({
                type: 'message',
                role: 'user',
                content: [{ type: 'input_text', text: 'what time is it' }],
            });
        }
    );
});
