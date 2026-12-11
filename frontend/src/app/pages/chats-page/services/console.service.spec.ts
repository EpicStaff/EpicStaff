import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import type { Mock } from 'vitest';

import { AgentDefinition } from '../../../features/agent-definitions/models/agent-definition.model';
import { AuthService } from '../../../services/auth/auth.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { ChatsSidebarItemComponent } from '../components/chats-sidebar/chats-sidebar-item/chats-sidebar-item.component';
import { ChatAgent } from '../models/chat-agent.model';
import { ChatsService } from './chats.service';
import { ConnectionResult, ConsoleService } from './console.service';
import { WavStreamPlayerService } from './wav-player.service';
import { WavRecorderService } from './wav-recorder.service';

/**
 * Stands in for the browser's WebSocket to the realtime service: it opens at once and records every event sent.
 * With `opensAtOnce` off it stays connecting until the test calls `open` or `failToOpen`.
 */
class FakeRealtimeSocket {
    static last: FakeRealtimeSocket | null = null;
    static opensAtOnce = true;
    static created: FakeRealtimeSocket[] = [];

    readonly sent: Record<string, unknown>[] = [];
    closed = false;

    private readonly listeners = new Map<string, ((event: unknown) => void)[]>();

    constructor(readonly url: string) {
        FakeRealtimeSocket.last = this;
        FakeRealtimeSocket.created.push(this);
        if (FakeRealtimeSocket.opensAtOnce) {
            setTimeout(() => this.open());
        }
    }

    open(): void {
        this.emit('open', {});
    }

    failToOpen(): void {
        this.emit('error', {});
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

    close(): void {
        this.closed = true;
    }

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

        expect(toast.error).toHaveBeenCalledOnce();
        const [message, , , options] = vi.mocked(toast.error).mock.calls[0];
        expect(message).toBe(
            'This run uses resources of the plugin "Weather", which is suspended in this organization.'
        );
        expect(options?.fullText ?? false).toBe(false);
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
        // The start behind the chat's "Type instead" button.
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

describe('ConsoleService start overtaken while it connects', () => {
    let http: HttpTestingController;
    let service: ConsoleService;
    let toast: { error: Mock; warning: Mock };
    let microphone: { beginRecording: Mock; startRecording: Mock; stopRecording: Mock; getStatus: Mock };
    let selectedAgent: WritableSignal<ChatAgent | null>;

    /** A second agent with a realtime config, to switch to in the sidebar. */
    const OTHER_AGENT: ChatAgent = {
        agent: { id: 8, name: 'Billing' } as AgentDefinition,
        realtime: { ...AGENT.realtime, agent_definition: 8 },
    };

    beforeEach(() => {
        vi.stubGlobal('WebSocket', FakeRealtimeSocket);
        // jsdom has no ResizeObserver; the sidebar item's overflow tooltip only needs it to exist.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        FakeRealtimeSocket.opensAtOnce = false;
        FakeRealtimeSocket.created = [];
        toast = { error: vi.fn(), warning: vi.fn() };
        // The browser's microphone: it opens at once; `stopRecording` closing it is what the user sees go off.
        microphone = {
            beginRecording: vi.fn(() => Promise.resolve(true)),
            startRecording: vi.fn(() => Promise.resolve(true)),
            stopRecording: vi.fn(() => Promise.resolve()),
            getStatus: vi.fn(() => 'recording'),
        };
        selectedAgent = signal<ChatAgent | null>(AGENT);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: ConfigService,
                    useValue: { apiUrl: '/api/', realtimeApiUrl: 'ws://realtime', isRealtimeEnabled: true },
                },
                {
                    provide: ChatsService,
                    useValue: {
                        selectedChatAgent$: selectedAgent,
                        setSelectedChatAgent: (agent: ChatAgent | null) => selectedAgent.set(agent),
                    },
                },
                { provide: ToastService, useValue: toast },
                { provide: AuthService, useValue: { getAccessToken: () => null } },
                { provide: WavRecorderService, useValue: microphone },
                {
                    provide: WavStreamPlayerService,
                    useValue: { connect: () => Promise.resolve(true), interrupt: () => Promise.resolve(null) },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        service = TestBed.inject(ConsoleService);
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
    });

    afterEach(async () => {
        await service.disconnectConversation();
        http.verify();
        FakeRealtimeSocket.opensAtOnce = true;
        FakeRealtimeSocket.last = null;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    /** Starts a voice chat and answers its init request; returns once its socket exists and is still connecting. */
    async function startConnecting(
        connectionKey: string
    ): Promise<{ result: Promise<ConnectionResult>; socket: FakeRealtimeSocket }> {
        const result = firstValueFrom(service.connectConversation({ audio: true }));
        // A start over a connected chat sends its init request only after a short pause.
        const request = await vi.waitFor(() => http.expectOne({ method: 'POST', url: '/api/init-realtime/' }));
        request.flush({ connection_key: connectionKey });
        const socket = await vi.waitFor(() => {
            const created = FakeRealtimeSocket.created.find((candidate) =>
                candidate.url.includes(`connection_key=${connectionKey}`)
            );
            if (!created) throw new Error(`no socket for ${connectionKey} yet`);
            return created;
        });
        return { result, socket };
    }

    it('ends a start that a disconnect overtook: closed again, not connected, microphone off, no error shown', async () => {
        const start = await startConnecting('key-1');

        await service.disconnectConversation();
        microphone.stopRecording.mockClear();
        start.socket.open();

        expect((await start.result).success).toBe(false);
        expect(start.socket.closed).toBe(true);
        expect(service.isClientConnected()).toBe(false);
        expect(service.isConversationConnected()).toBe(false);
        expect(microphone.stopRecording).toHaveBeenCalled();
        expect(toast.error).not.toHaveBeenCalled();
    });

    it('selecting another agent in the sidebar ends the start still connecting for the previous one', async () => {
        const start = await startConnecting('key-1');
        const fixture = TestBed.createComponent(ChatsSidebarItemComponent);
        fixture.componentRef.setInput('chatAgent', OTHER_AGENT);
        fixture.detectChanges();

        (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('.chat-item')!.click();
        start.socket.open();

        expect((await start.result).success).toBe(false);
        expect(start.socket.closed).toBe(true);
        expect(service.isConversationConnected()).toBe(false);
    });

    it('a start overtaken by a newer one closes only its own connection once it opens', async () => {
        const first = await startConnecting('key-1');
        const second = await startConnecting('key-2');
        second.socket.open();
        expect((await second.result).success).toBe(true);

        first.socket.open();

        expect((await first.result).success).toBe(false);
        expect(first.socket.closed).toBe(true);
        await expectNewerStartUntouched(second.socket);
    });

    it('a start overtaken by a newer one whose connection then fails reports nothing and leaves the newer one', async () => {
        const first = await startConnecting('key-1');
        const second = await startConnecting('key-2');
        second.socket.open();
        expect((await second.result).success).toBe(true);

        first.socket.failToOpen();

        expect((await first.result).success).toBe(false);
        await expectNewerStartUntouched(second.socket);
    });

    it('a disconnect during the init request ends the start before it asks for the microphone or opens a socket', async () => {
        const result = firstValueFrom(service.connectConversation({ audio: true }));
        const request = http.expectOne({ method: 'POST', url: '/api/init-realtime/' });

        await service.disconnectConversation();
        request.flush({ connection_key: 'key-1' });

        expect((await result).success).toBe(false);
        expect(microphone.beginRecording).not.toHaveBeenCalled();
        expect(FakeRealtimeSocket.created).toEqual([]);
        expect(toast.error).not.toHaveBeenCalled();
    });

    it('a start overtaken by a newer one during the init request shows no error when that request fails', async () => {
        const first = firstValueFrom(service.connectConversation({ audio: true }));
        const second = firstValueFrom(service.connectConversation({ audio: true }));
        const [firstRequest, secondRequest] = http.match({ method: 'POST', url: '/api/init-realtime/' });
        secondRequest.flush({ connection_key: 'key-2' });
        const secondSocket = await vi.waitFor(() => {
            if (!FakeRealtimeSocket.last) throw new Error('no socket for key-2 yet');
            return FakeRealtimeSocket.last;
        });
        secondSocket.open();
        expect((await second).success).toBe(true);

        firstRequest.flush({ detail: 'Internal error' }, { status: 500, statusText: 'Internal Server Error' });

        expect((await first).success).toBe(false);
        await expectNewerStartUntouched(secondSocket);
    });

    describe('the microphone permission prompt still open when the chat is ended', () => {
        let grantMicrophone: (granted: boolean) => void;

        beforeEach(() => {
            microphone.beginRecording.mockImplementationOnce(
                () => new Promise<boolean>((resolve) => (grantMicrophone = resolve))
            );
        });

        /** Answers the start's init request; returns once the browser asks for the microphone. */
        async function answerUntilMicrophonePrompt(): Promise<void> {
            http.expectOne({ method: 'POST', url: '/api/init-realtime/' }).flush({ connection_key: 'key-1' });
            await vi.waitFor(() => expect(microphone.beginRecording).toHaveBeenCalled());
        }

        /** The microphone granted after the chat ended is closed again and nothing is left connected. */
        async function expectEndedWithMicrophoneOff(): Promise<void> {
            await vi.waitFor(() => expect(microphone.stopRecording).toHaveBeenCalled());
            expect(FakeRealtimeSocket.created.every((socket) => socket.closed)).toBe(true);
            expect(service.isClientConnected()).toBe(false);
            expect(service.isConversationConnected()).toBe(false);
            expect(service.isConnected()).toBe(false);
            expect(await service.sendTextMessage('anyone there?')).toBe(false);
            expect(toast.error).not.toHaveBeenCalled();
        }

        it('a disconnect while the prompt is open closes the microphone once it is granted', async () => {
            const result = firstValueFrom(service.connectConversation({ audio: true }));
            await answerUntilMicrophonePrompt();

            await service.disconnectConversation();
            grantMicrophone(true);

            expect((await result).success).toBe(false);
            await expectEndedWithMicrophoneOff();
        });

        it('closing the chat while the prompt is open closes the microphone once it is granted', async () => {
            const subscription = service.connectConversation({ audio: true }).subscribe();
            await answerUntilMicrophonePrompt();

            // What the chats page does when it is left: its start is unsubscribed, then the conversation disconnected.
            subscription.unsubscribe();
            await service.disconnectConversation();
            grantMicrophone(true);

            await expectEndedWithMicrophoneOff();
        });
    });

    it('a disconnect still stopping the old chat leaves alone the newer chat started meanwhile', async () => {
        const old = await startConnecting('key-1');
        old.socket.open();
        expect((await old.result).success).toBe(true);
        let releaseMicrophone!: () => void;
        microphone.stopRecording.mockImplementationOnce(
            () => new Promise<void>((resolve) => (releaseMicrophone = resolve))
        );

        const disconnecting = service.disconnectConversation();
        const newer = await startConnecting('key-2');
        releaseMicrophone();
        await disconnecting;
        newer.socket.open();

        expect((await newer.result).success).toBe(true);
        expect(old.socket.closed).toBe(true);
        expect(newer.socket.closed).toBe(false);
        expect(service.isClientConnected()).toBe(true);
        expect(service.isConversationConnected()).toBe(true);
        newer.socket.sent.length = 0;
        expect(await service.sendTextMessage('still there?')).toBe(true);
        expect(newer.socket.sent.map((event) => event['type'])).toEqual(['conversation.item.create']);
        // The newer chat still hears its server: the wake-word hint follows its chat mode.
        newer.socket.serverSends({ type: 'chat_mode.updated', mode: 'listen', wake_word: 'Jarvis' });
        expect(service.chatMode()).toEqual(expect.objectContaining({ mode: 'listen', wake_word: 'Jarvis' }));
    });

    /** The newer start stays connected on its own socket with the microphone on, and no error was shown. */
    async function expectNewerStartUntouched(socket: FakeRealtimeSocket): Promise<void> {
        expect(socket.closed).toBe(false);
        expect(service.isClientConnected()).toBe(true);
        expect(service.isConversationConnected()).toBe(true);
        expect(microphone.stopRecording).not.toHaveBeenCalled();
        expect(toast.error).not.toHaveBeenCalled();
        socket.sent.length = 0;
        expect(await service.sendTextMessage('still there?')).toBe(true);
        expect(socket.sent.map((event) => event['type'])).toEqual(['conversation.item.create']);
    }
});

/**
 * The browser's microphone as WavRecorderService drives it: `begin` opens a device (paused), `record` hands its audio
 * to a callback, `end` releases it. Like wavtools, it refuses to open a second device before the first is released.
 */
class FakeMicrophone {
    status: 'ended' | 'paused' | 'recording' = 'ended';
    /** The device open now; null when the microphone is released. */
    openDevice: string | null = null;
    /** Every device opened, in order. */
    readonly opened: string[] = [];
    /** Devices the browser refuses to open. */
    readonly refused = new Set<string>();
    /** When set, the next recording fails to start although the device opened. */
    failNextStart = false;
    /** When set, `begin` waits for the test to call it before the device opens. */
    holdNextBegin: ((release: () => void) => void) | null = null;

    private callback: ((data: { mono: Int16Array }) => void) | null = null;

    readonly beginRecording = async (deviceId?: string): Promise<boolean> => {
        const hold = this.holdNextBegin;
        this.holdNextBegin = null;
        if (hold) {
            await new Promise<void>((resolve) => hold(resolve));
        } else {
            await new Promise((resolve) => setTimeout(resolve));
        }
        if (this.status !== 'ended') {
            throw new Error('Already connected: please call .end() to start over');
        }
        const device = deviceId ?? 'saved-mic';
        if (this.refused.has(device)) {
            return false;
        }
        this.status = 'paused';
        this.openDevice = device;
        this.opened.push(device);
        return true;
    };

    readonly startRecording = async (callback: (data: { mono: Int16Array }) => void): Promise<boolean> => {
        if (this.status === 'ended' || this.failNextStart) {
            this.failNextStart = false;
            return false;
        }
        this.status = 'recording';
        this.callback = callback;
        return true;
    };

    readonly pauseRecording = async (): Promise<boolean> => {
        this.status = 'paused';
        return true;
    };

    readonly stopRecording = async (): Promise<boolean> => {
        this.status = 'ended';
        this.openDevice = null;
        this.callback = null;
        return true;
    };

    readonly getStatus = (): 'ended' | 'paused' | 'recording' => this.status;

    /** The user speaks: a recording microphone hands one chunk to its callback. */
    speak(): void {
        if (this.status === 'recording') {
            this.callback?.({ mono: new Int16Array([1, 2, 3]) });
        }
    }
}

describe('ConsoleService microphone switch', () => {
    let http: HttpTestingController;
    let service: ConsoleService;
    let microphone: FakeMicrophone;
    /** The player's interrupt, the step of an end that comes after the microphone is stopped. */
    let interruptPlayer: () => Promise<null>;

    beforeEach(() => {
        vi.stubGlobal('WebSocket', FakeRealtimeSocket);
        FakeRealtimeSocket.created = [];
        microphone = new FakeMicrophone();
        interruptPlayer = () => Promise.resolve(null);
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
                { provide: WavRecorderService, useValue: microphone },
                {
                    provide: WavStreamPlayerService,
                    useValue: { connect: () => Promise.resolve(true), interrupt: () => interruptPlayer() },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        service = TestBed.inject(ConsoleService);
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
    });

    afterEach(async () => {
        await service.disconnectConversation();
        http.verify();
        FakeRealtimeSocket.last = null;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    /** Starts a voice conversation on the saved microphone; returns its socket once it is recording. */
    async function startSpeaking(): Promise<FakeRealtimeSocket> {
        const result = firstValueFrom(service.connectConversation({ audio: true }));
        http.expectOne({ method: 'POST', url: '/api/init-realtime/' }).flush({ connection_key: 'key-1' });
        expect((await result).success).toBe(true);
        expect(microphone.status).toBe('recording');
        const socket = FakeRealtimeSocket.last!;
        socket.sent.length = 0;
        return socket;
    }

    /** The audio events the agent received. */
    function sentAudio(socket: FakeRealtimeSocket): Record<string, unknown>[] {
        return socket.sent.filter((event) => event['type'] === 'input_audio_buffer.append');
    }

    it('moves a recording conversation to the picked microphone, whose audio still reaches the agent', async () => {
        const socket = await startSpeaking();

        expect(await service.switchMicrophone('mic-2')).toBe(true);

        expect(microphone.openDevice).toBe('mic-2');
        expect(microphone.status).toBe('recording');
        microphone.speak();
        expect(sentAudio(socket)).toHaveLength(1);
    });

    it('a switch while muted only releases the microphone; it opens nothing until the unmute', async () => {
        await startSpeaking();
        await microphone.pauseRecording();

        expect(await service.switchMicrophone('mic-2')).toBe(true);

        expect(microphone.status).toBe('ended');
        expect(microphone.opened).toEqual(['saved-mic']);
    });

    it('a picked microphone that cannot be opened resolves false with no microphone left open', async () => {
        await startSpeaking();
        microphone.refused.add('mic-2');

        expect(await service.switchMicrophone('mic-2')).toBe(false);

        expect(microphone.status).toBe('ended');
        expect(microphone.openDevice).toBeNull();
    });

    it('two quick picks end with the second microphone recording', async () => {
        const socket = await startSpeaking();

        const results = await Promise.all([service.switchMicrophone('mic-2'), service.switchMicrophone('mic-3')]);

        expect(results).toEqual([true, true]);
        expect(microphone.openDevice).toBe('mic-3');
        expect(microphone.status).toBe('recording');
        microphone.speak();
        expect(sentAudio(socket)).toHaveLength(1);
    });

    /**
     * Ends the conversation; with `finished: false` the end is left in progress (still showing connected) until the
     * returned function is called.
     */
    async function endConversation(finished: boolean): Promise<() => Promise<unknown>> {
        if (finished) {
            await service.disconnectConversation();
            return () => Promise.resolve();
        }
        let finishInterrupt!: () => void;
        interruptPlayer = () => new Promise((resolve) => (finishInterrupt = () => resolve(null)));
        const ended = service.disconnectConversation();
        await vi.waitFor(() => expect(finishInterrupt).toBeDefined());
        expect(service.isConversationConnected()).toBe(true);
        return () => {
            finishInterrupt();
            return ended;
        };
    }

    it.each([
        { when: 'after the end', endFinished: true },
        { when: 'while the end is still in progress', endFinished: false },
    ])('a conversation ended while the picked microphone opens closes it again ($when)', async ({ endFinished }) => {
        const socket = await startSpeaking();
        let openMicrophone!: () => void;
        microphone.holdNextBegin = (release) => (openMicrophone = release);
        const switched = service.switchMicrophone('mic-2');
        await vi.waitFor(() => expect(openMicrophone).toBeDefined());

        const finishEnd = await endConversation(endFinished);
        openMicrophone();

        expect(await switched).toBe(false);
        await finishEnd();
        expect(microphone.status).toBe('ended');
        expect(microphone.openDevice).toBeNull();
        microphone.speak();
        expect(sentAudio(socket)).toEqual([]);
    });

    it.each([
        { change: 'a switch', queue: (consoleService: ConsoleService) => consoleService.switchMicrophone('mic-3') },
        { change: 'an unmute', queue: (consoleService: ConsoleService) => consoleService.resumeRecording() },
    ])('$change queued before the end opens no microphone', async ({ queue }) => {
        await startSpeaking();
        let openMicrophone!: () => void;
        microphone.holdNextBegin = (release) => (openMicrophone = release);
        const switched = service.switchMicrophone('mic-2');
        await vi.waitFor(() => expect(openMicrophone).toBeDefined());
        const queued = queue(service);

        // The queued change runs while the conversation still shows connected.
        const finishEnd = await endConversation(false);
        openMicrophone();

        expect(await switched).toBe(false);
        expect(await queued).toBe(false);
        await finishEnd();
        expect(microphone.opened).toEqual(['saved-mic', 'mic-2']);
        expect(microphone.status).toBe('ended');
    });

    it('an unmute whose recording fails to start releases the microphone', async () => {
        await startSpeaking();
        await microphone.pauseRecording();
        microphone.failNextStart = true;

        expect(await service.resumeRecording()).toBe(false);

        expect(microphone.status).toBe('ended');
        expect(microphone.openDevice).toBeNull();
    });
});
