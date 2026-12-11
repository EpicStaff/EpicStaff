import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, output, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { firstValueFrom } from 'rxjs';
import type { Mock } from 'vitest';

import { AgentDefinition } from '../../../../../../features/agent-definitions/models/agent-definition.model';
import { AuthService } from '../../../../../../services/auth/auth.service';
import { ConfigService } from '../../../../../../services/config';
import { ToastService } from '../../../../../../services/notifications';
import { ChatAgent } from '../../../../models/chat-agent.model';
import { ChatsService } from '../../../../services/chats.service';
import { ConsoleService } from '../../../../services/console.service';
import { WavStreamPlayerService } from '../../../../services/wav-player.service';
import { WavRecorderService } from '../../../../services/wav-recorder.service';
import { ChatControlsComponent } from './chat-controls.component';
import { MicrophoneSelectorComponent } from './microphone-selector/microphone-selector.component';
import { VoiceVisualizerComponent } from './voice-visualizer/voice-visualizer.component';

/** Stands in for the browser's WebSocket to the realtime service: the test plays the server by calling `receive`. */
class FakeRealtimeSocket {
    static last: FakeRealtimeSocket | null = null;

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

    send(): void {}

    close(): void {}

    receive(message: object): void {
        this.emit('message', { data: JSON.stringify(message) });
    }

    private emit(type: string, event: unknown): void {
        (this.listeners.get(type) ?? []).forEach((listener) => listener(event));
    }
}

// jsdom has no ResizeObserver; the buttons' collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/**
 * Stands in for the recorder's audio worklet: it answers every event at once and records which ones it got,
 * so `start` in `events` means audio was being captured.
 */
class FakeAudioWorkletNode {
    static events: string[] = [];

    readonly port: { onmessage: ((message: { data: unknown }) => void) | null; postMessage(message: unknown): void } = {
        onmessage: null,
        postMessage: (message: unknown) => {
            const { event, id } = message as { event: string; id: number };
            FakeAudioWorkletNode.events.push(event);
            const data =
                event === 'export'
                    ? { audio: { bitsPerSample: 16, channels: [new Float32Array(0)], data: new Int16Array(0) } }
                    : {};
            this.port.onmessage?.({ data: { event: 'receipt', id, data } });
        },
    };

    connect(): void {}
    disconnect(): void {}
}

// jsdom has no Web Audio; the recorder only wires these nodes together.
class FakeAudioContext {
    readonly audioWorklet = { addModule: () => Promise.resolve() };

    createMediaStreamSource(): { connect(node: unknown): unknown; disconnect(): void } {
        return { connect: (node) => node, disconnect: () => undefined };
    }

    createAnalyser(): { connect(): void; disconnect(): void } {
        return { connect: () => undefined, disconnect: () => undefined };
    }
}

/** A microphone stream whose single track records whether it was released. */
function microphoneStream(): { stream: MediaStream; track: { stop: Mock } } {
    const track = { stop: vi.fn() };
    return { stream: { getTracks: () => [track] } as unknown as MediaStream, track };
}

const MICROPHONE = { deviceId: 'mic-1', kind: 'audioinput', label: 'Microphone' } as MediaDeviceInfo;

// The visualizer draws on a canvas and the selector lists devices; neither is under test.
@Component({ selector: 'app-voice-visualizer', template: '' })
class VoiceVisualizerStubComponent {}

@Component({ selector: 'app-microphone-selector', template: '' })
class MicrophoneSelectorStubComponent {
    readonly appearance = input<'split' | 'toolbar'>('split');
    readonly disabled = input<boolean>(false);
    readonly menuAnchor = input<HTMLElement | null>(null);
    readonly deviceChanged = output<string>();
}

const AGENT: ChatAgent = {
    agent: { id: 7, name: 'Concierge' } as AgentDefinition,
    realtime: {
        agent_definition: 7,
        openai_config: 4,
        elevenlabs_config: null,
        gemini_config: null,
        voice: 'marin',
        wake_word: 'Jarvis',
        stop_prompt: null,
        language: null,
        voice_recognition_prompt: null,
    },
};

describe('ChatControlsComponent', () => {
    let fixture: ComponentFixture<ChatControlsComponent>;
    let host: HTMLElement;
    let http: HttpTestingController;
    let toast: { error: Mock; warning: Mock; success: Mock; info: Mock };
    let getUserMedia: Mock;

    beforeEach(() => {
        vi.stubGlobal('WebSocket', FakeRealtimeSocket);
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.stubGlobal('AudioContext', FakeAudioContext);
        vi.stubGlobal('AudioWorkletNode', FakeAudioWorkletNode);
        FakeAudioWorkletNode.events = [];
        // A browser that refuses the microphone: each call is a permission prompt the user saw.
        getUserMedia = vi.fn(() => Promise.reject(new DOMException('Permission denied', 'NotAllowedError')));
        Object.defineProperty(navigator, 'mediaDevices', {
            configurable: true,
            value: {
                getUserMedia,
                enumerateDevices: () => Promise.resolve([MICROPHONE]),
                addEventListener: () => undefined,
            },
        });
        toast = { error: vi.fn(), warning: vi.fn(), success: vi.fn(), info: vi.fn() };

        TestBed.configureTestingModule({
            imports: [ChatControlsComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: ConfigService,
                    useValue: { apiUrl: '/api/', realtimeApiUrl: 'ws://realtime', isRealtimeEnabled: true },
                },
                { provide: ChatsService, useValue: { selectedChatAgent$: signal<ChatAgent | null>(AGENT) } },
                { provide: ToastService, useValue: toast },
                { provide: AuthService, useValue: { getAccessToken: () => null } },
                {
                    provide: WavStreamPlayerService,
                    useValue: {
                        connect: () => Promise.resolve(true),
                        interrupt: () => Promise.resolve(null),
                        add16BitPCM: () => undefined,
                    },
                },
            ],
        });
        TestBed.overrideComponent(ChatControlsComponent, {
            remove: { imports: [VoiceVisualizerComponent, MicrophoneSelectorComponent] },
            add: { imports: [VoiceVisualizerStubComponent, MicrophoneSelectorStubComponent] },
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(ChatControlsComponent);
        host = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        // A refused microphone and the closing session log errors; keep the test output clean.
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
    });

    afterEach(async () => {
        await TestBed.inject(ConsoleService).disconnectConversation();
        FakeRealtimeSocket.last = null;
        delete (navigator as { mediaDevices?: unknown }).mediaDevices;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    /** A button by its accessible name: its aria-label, else its text. */
    function button(name: string): HTMLButtonElement | undefined {
        return Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => (candidate.getAttribute('aria-label') ?? candidate.textContent!.trim()) === name
        );
    }

    /** Lets the connection finish (its HTTP answer, the socket opening, the recorder) and renders. */
    async function settle(): Promise<void> {
        for (let round = 0; round < 10; round++) {
            await new Promise((resolve) => setTimeout(resolve, 50));
        }
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    function answerInitRealtime(): void {
        http.expectOne({ method: 'POST', url: '/api/init-realtime/' }).flush({ connection_key: 'key-1' });
    }

    it('starts by typing without the microphone and asks for it only on unmute', async () => {
        expect(button('Start Speaking')).toBeDefined();
        expect(button('Type instead')).toBeDefined();

        button('Type instead')!.click();
        fixture.detectChanges();
        answerInitRealtime();
        await settle();

        expect(host.querySelector('textarea[aria-label="Message"]')).not.toBeNull();
        expect(getUserMedia).not.toHaveBeenCalled();
        const muteButton = button('Mute microphone')!;
        expect(muteButton.getAttribute('aria-pressed')).toBe('true');

        muteButton.click();
        await settle();

        expect(getUserMedia).toHaveBeenCalledTimes(1);
        const shownToasts = [...toast.warning.mock.calls, ...toast.error.mock.calls].map(([message]) => message);
        expect(shownToasts).toContainEqual(expect.stringMatching(/microphone permission/i));
        expect(button('End conversation')).toBeDefined();
        expect(button('Mute microphone')!.getAttribute('aria-pressed')).toBe('true');
    });

    it('closes a microphone the browser grants only after the conversation ended, without recording', async () => {
        // The browser lists the microphone, then holds the prompt that opens it for recording.
        let grantMicrophone!: (stream: MediaStream) => void;
        const { stream: listingStream } = microphoneStream();
        getUserMedia
            .mockImplementationOnce(() => Promise.resolve(listingStream))
            .mockImplementationOnce(() => new Promise<MediaStream>((resolve) => (grantMicrophone = resolve)));
        button('Type instead')!.click();
        fixture.detectChanges();
        answerInitRealtime();
        await settle();

        button('Mute microphone')!.click();
        await settle();
        expect(getUserMedia).toHaveBeenCalledTimes(2);
        button('End conversation')!.click();
        await settle();
        const { stream: grantedStream, track } = microphoneStream();
        grantMicrophone(grantedStream);
        await settle();

        expect(track.stop).toHaveBeenCalled();
        expect(FakeAudioWorkletNode.events).not.toContain('start');
        expect(button('Start Speaking')).toBeDefined();
    });

    it('keeps the chat connected and muted with one toast when known devices still refuse to open', async () => {
        // Devices known from an earlier conversation: the unmute skips the listing and the open itself is refused.
        TestBed.inject(WavRecorderService).audioDevices.set([MICROPHONE]);
        button('Type instead')!.click();
        fixture.detectChanges();
        answerInitRealtime();
        await settle();

        button('Mute microphone')!.click();
        await settle();

        expect(getUserMedia).toHaveBeenCalledTimes(1);
        const shownToasts = [...toast.warning.mock.calls, ...toast.error.mock.calls].map(([message]) => message);
        expect(shownToasts).toEqual([expect.stringMatching(/microphone permission/i)]);
        expect(host.querySelector('textarea[aria-label="Message"]')).not.toBeNull();
        expect(button('End conversation')).toBeDefined();
        expect(button('Mute microphone')!.getAttribute('aria-pressed')).toBe('true');
    });

    it('a picked microphone that cannot be opened mid-conversation shows one toast and leaves the chat muted', async () => {
        // The browser lists and opens the microphone for Start Speaking, then refuses the one picked.
        getUserMedia
            .mockImplementationOnce(() => Promise.resolve(microphoneStream().stream))
            .mockImplementationOnce(() => Promise.resolve(microphoneStream().stream));
        button('Start Speaking')!.click();
        fixture.detectChanges();
        await vi.waitFor(() => answerInitRealtime());
        await settle();
        expect(button('Mute microphone')!.getAttribute('aria-pressed')).toBe('false');

        const selector = fixture.debugElement.query(By.directive(MicrophoneSelectorStubComponent));
        (selector.componentInstance as MicrophoneSelectorStubComponent).deviceChanged.emit('mic-2');
        await settle();

        const shownToasts = [...toast.warning.mock.calls, ...toast.error.mock.calls];
        expect(shownToasts).toHaveLength(1);
        expect(button('End conversation')).toBeDefined();
        expect(button('Mute microphone')!.getAttribute('aria-pressed')).toBe('true');
    });

    it('a mute clicked while the picked microphone opens leaves the chat muted, with nothing recording', async () => {
        let grantPicked!: (stream: MediaStream) => void;
        getUserMedia
            .mockImplementationOnce(() => Promise.resolve(microphoneStream().stream))
            .mockImplementationOnce(() => Promise.resolve(microphoneStream().stream))
            .mockImplementationOnce(() => new Promise<MediaStream>((resolve) => (grantPicked = resolve)));
        button('Start Speaking')!.click();
        fixture.detectChanges();
        await vi.waitFor(() => answerInitRealtime());
        await settle();
        const selector = fixture.debugElement.query(By.directive(MicrophoneSelectorStubComponent));
        (selector.componentInstance as MicrophoneSelectorStubComponent).deviceChanged.emit('mic-2');
        await vi.waitFor(() => expect(grantPicked).toBeDefined());

        button('Mute microphone')!.click();
        grantPicked(microphoneStream().stream);
        await settle();

        expect(TestBed.inject(WavRecorderService).getStatus()).not.toBe('recording');
        expect(button('Mute microphone')!.getAttribute('aria-pressed')).toBe('true');
    });

    it('shows the wake word in the status line only while the agent waits for it', async () => {
        const statusLine = (): HTMLElement | null => host.querySelector('[role="status"]');
        // Present before anything is said, so a screen reader announces the first hint.
        expect(statusLine()).not.toBeNull();
        // Given a connected session; how it was started does not matter to the hint.
        const connected = firstValueFrom(TestBed.inject(ConsoleService).connectConversation());
        answerInitRealtime();
        expect((await connected).success).toBe(true);
        await settle();

        FakeRealtimeSocket.last!.receive({ type: 'chat_mode.updated', mode: 'listen', wake_word: 'Jarvis' });
        fixture.detectChanges();
        expect(statusLine()!.textContent).toContain('Jarvis');

        FakeRealtimeSocket.last!.receive({ type: 'chat_mode.updated', mode: 'conversation', wake_word: 'Jarvis' });
        fixture.detectChanges();
        expect(statusLine()).not.toBeNull();
        expect(statusLine()!.textContent!.trim()).toBe('');
    });
});
