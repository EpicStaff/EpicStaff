import { TestBed } from '@angular/core/testing';
import type { MockInstance } from 'vitest';

import { RecordedAudioChunk, WavRecorderService } from './wav-recorder.service';

const FIREFOX_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0';

/** The recorder's audio worklet: it answers every event at once; the test plays the microphone by calling `capture`. */
class FakeAudioWorkletNode {
    static last: FakeAudioWorkletNode | null = null;

    readonly port: { onmessage: ((message: { data: unknown }) => void) | null; postMessage(message: unknown): void } = {
        onmessage: null,
        postMessage: (message: unknown) => {
            const { id } = message as { id: number };
            this.port.onmessage?.({ data: { event: 'receipt', id, data: {} } });
        },
    };

    constructor() {
        FakeAudioWorkletNode.last = this;
    }

    /** Delivers one block of captured PCM16 mono audio, the way the worklet posts it. */
    capture(samples: Int16Array): void {
        this.port.onmessage?.({ data: { event: 'chunk', data: { mono: samples.buffer, raw: samples.buffer } } });
    }

    connect(): void {}
    disconnect(): void {}
}

/**
 * Firefox's Web Audio with a 48 kHz microphone: a context runs at 48 kHz unless asked otherwise, and a microphone
 * cannot be connected to a context at any other rate.
 */
class FirefoxAudioContext {
    readonly sampleRate: number;
    readonly audioWorklet = { addModule: () => Promise.resolve() };

    constructor(options?: { sampleRate?: number }) {
        this.sampleRate = options?.sampleRate ?? 48000;
    }

    createMediaStreamSource(): { connect(node: unknown): unknown; disconnect(): void } {
        if (this.sampleRate !== 48000) {
            throw new DOMException('AudioContext sample-rate differs from the microphone', 'NotSupportedError');
        }
        return { connect: (node) => node, disconnect: () => undefined };
    }

    createAnalyser(): { connect(): void; disconnect(): void } {
        return { connect: () => undefined, disconnect: () => undefined };
    }

    close(): Promise<void> {
        return Promise.resolve();
    }
}

describe('WavRecorderService on Firefox', () => {
    let alert: MockInstance<typeof window.alert>;

    beforeEach(() => {
        vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(FIREFOX_USER_AGENT);
        vi.stubGlobal('AudioContext', FirefoxAudioContext);
        vi.stubGlobal('AudioWorkletNode', FakeAudioWorkletNode);
        alert = vi.spyOn(window, 'alert').mockImplementation(() => undefined);
        const track = { stop: () => undefined };
        Object.defineProperty(navigator, 'mediaDevices', {
            configurable: true,
            value: {
                getUserMedia: () => Promise.resolve({ getTracks: () => [track] }),
                enumerateDevices: () =>
                    Promise.resolve([{ deviceId: 'mic-1', kind: 'audioinput', label: 'Microphone' }]),
                addEventListener: () => undefined,
            },
        });
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
        TestBed.configureTestingModule({});
    });

    afterEach(() => {
        FakeAudioWorkletNode.last = null;
        delete (navigator as { mediaDevices?: unknown }).mediaDevices;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it('records without an alert and hands on 48 kHz audio as 24 kHz', async () => {
        const recorder = TestBed.inject(WavRecorderService);
        const sentChunks: RecordedAudioChunk[] = [];

        expect(await recorder.beginRecording('mic-1')).toBe(true);
        expect(await recorder.startRecording((chunk) => sentChunks.push(chunk), 8192)).toBe(true);
        // 0.1 s of microphone audio at 48 kHz.
        FakeAudioWorkletNode.last!.capture(new Int16Array(4800).fill(1000));

        expect(alert).not.toHaveBeenCalled();
        expect(sentChunks).toHaveLength(1);
        const { mono } = sentChunks[0];
        expect(mono).toBeInstanceOf(Int16Array);
        expect(mono.length).toBe(2400);
        // The realtime client sends `mono.buffer` whole: a view into a larger buffer would send stray samples.
        expect(mono.buffer.byteLength).toBe(4800);
    });
});

/** A microphone stream whose single track records whether it was released. */
function microphoneStream(): { stream: MediaStream; stop: MockInstance<() => void> } {
    const track = { stop: () => undefined };
    const stop = vi.spyOn(track, 'stop');
    return { stream: { getTracks: () => [track] } as unknown as MediaStream, stop };
}

describe('WavRecorderService begin that fails', () => {
    let getUserMedia: MockInstance<() => Promise<MediaStream>>;
    /** What the next audio worklet load does; the test settles it. */
    let loadWorklet: () => Promise<void>;

    class ScriptedAudioContext {
        readonly audioWorklet = { addModule: () => loadWorklet() };

        createMediaStreamSource(): { connect(node: unknown): unknown; disconnect(): void } {
            return { connect: (node) => node, disconnect: () => undefined };
        }

        createAnalyser(): { connect(): void; disconnect(): void } {
            return { connect: () => undefined, disconnect: () => undefined };
        }
    }

    beforeEach(() => {
        vi.stubGlobal('AudioContext', ScriptedAudioContext);
        vi.stubGlobal('AudioWorkletNode', FakeAudioWorkletNode);
        const mediaDevices = {
            getUserMedia: (): Promise<MediaStream> =>
                Promise.reject(new DOMException('Permission denied', 'NotAllowedError')),
            enumerateDevices: () => Promise.resolve([{ deviceId: 'mic-1', kind: 'audioinput', label: 'Microphone' }]),
            addEventListener: () => undefined,
        };
        getUserMedia = vi.spyOn(mediaDevices, 'getUserMedia');
        Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: mediaDevices });
        loadWorklet = () => Promise.resolve();
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
        TestBed.configureTestingModule({});
    });

    afterEach(() => {
        FakeAudioWorkletNode.last = null;
        delete (navigator as { mediaDevices?: unknown }).mediaDevices;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it('releases the microphone it opened when the recorder cannot start on it', async () => {
        const opened = microphoneStream();
        getUserMedia.mockResolvedValueOnce(opened.stream);
        loadWorklet = () => Promise.reject(new Error('worklet failed to load'));

        expect(await TestBed.inject(WavRecorderService).beginRecording('mic-1')).toBe(false);

        expect(opened.stop).toHaveBeenCalled();
    });

    it('a refused microphone leaves the one another begin is still opening alone', async () => {
        const recorder = TestBed.inject(WavRecorderService);
        const opening = microphoneStream();
        getUserMedia.mockResolvedValueOnce(opening.stream);
        let workletLoaded!: () => void;
        loadWorklet = () => new Promise<void>((resolve) => (workletLoaded = resolve));
        const firstBegin = recorder.beginRecording('mic-1');
        await vi.waitFor(() => expect(workletLoaded).toBeDefined());

        // The second microphone is refused (the default getUserMedia).
        expect(await recorder.beginRecording('mic-2')).toBe(false);

        expect(opening.stop).not.toHaveBeenCalled();
        workletLoaded();
        expect(await firstBegin).toBe(true);
        expect(recorder.getStatus()).toBe('paused');
    });
});
