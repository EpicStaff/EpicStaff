import { Injectable, signal } from '@angular/core';
import { WavRecorder } from 'wavtools';
import { AudioAnalysisOutputType } from 'wavtools/dist/lib/analysis/audio_analysis';

import { PcmResampler, REALTIME_INPUT_SAMPLE_RATE } from './audio/pcm-resampler';

export const SELECTED_MICROPHONE_STORAGE_KEY = 'selected_microphone_id';

/** One recorded chunk as handed on: PCM16 mono at {@link REALTIME_INPUT_SAMPLE_RATE}. */
export interface RecordedAudioChunk {
    readonly mono: Int16Array;
}

/** What the wavtools worklet really passes: the buffers, although its typings say `Int16Array`. */
interface WavtoolsChunk {
    readonly mono: Int16Array | ArrayBuffer;
}

@Injectable({
    providedIn: 'root',
})
export class WavRecorderService {
    private wavRecorder: WavRecorder;
    private deviceListenerAttached = false;
    private devicesReadyPromise: Promise<MediaDeviceInfo[]> | null = null;

    public audioDevices = signal<MediaDeviceInfo[]>([]);
    public isRecording = signal<boolean>(false);
    public isPaused = signal<boolean>(false);
    public isInitialized = signal<boolean>(false);
    public isLoadingDevices = signal<boolean>(false);
    /** Last ensureDevicesReady failed because the browser blocked the mic. */
    public permissionBlocked = signal<boolean>(false);

    constructor() {
        // Firefox cannot connect a microphone to a context at another rate than the device's, so it records at the
        // native rate and every chunk is resampled to 24 kHz before it is handed on.
        const isFirefox = navigator.userAgent.includes('Firefox');
        let sampleRate = REALTIME_INPUT_SAMPLE_RATE;
        if (isFirefox) {
            const probeCtx = new AudioContext();
            sampleRate = probeCtx.sampleRate;
            void probeCtx.close();
        }

        this.wavRecorder = new WavRecorder({ sampleRate });
        // Intentionally no device/permission work here — only on user gesture.
    }

    /**
     * Request mic + load devices. Must run from a click/tap.
     * Safe to call repeatedly (retries after failure).
     */
    public ensureDevicesReady(): Promise<MediaDeviceInfo[]> {
        const existing = this.audioDevices().filter((d) => d.deviceId);
        if (existing.length > 0) {
            return Promise.resolve(existing);
        }

        if (this.devicesReadyPromise) {
            return this.devicesReadyPromise;
        }

        this.isLoadingDevices.set(true);
        this.permissionBlocked.set(false);

        this.devicesReadyPromise = this.loadDevicesFromUserGesture().finally(() => {
            this.isLoadingDevices.set(false);
            this.devicesReadyPromise = null;
        });

        return this.devicesReadyPromise;
    }

    private async loadDevicesFromUserGesture(): Promise<MediaDeviceInfo[]> {
        if (!navigator.mediaDevices?.getUserMedia || !navigator.mediaDevices.enumerateDevices) {
            this.isInitialized.set(true);
            this.audioDevices.set([]);
            return [];
        }

        let stream: MediaStream | null = null;
        try {
            // Always open a stream in this call (user gesture). Even when the site
            // already has permission, Chrome often needs this before deviceIds appear.
            stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            const devices = await navigator.mediaDevices.enumerateDevices();
            const audioInputs = devices.filter((d) => d.kind === 'audioinput');

            this.audioDevices.set(audioInputs);
            this.isInitialized.set(true);
            this.permissionBlocked.set(false);
            this.attachDeviceListener();
            return audioInputs;
        } catch (error) {
            console.error('Failed to access microphone / list devices:', error);
            const blocked =
                error instanceof DOMException &&
                (error.name === 'NotAllowedError' || error.name === 'PermissionDeniedError');
            this.permissionBlocked.set(blocked);
            this.isInitialized.set(true);
            this.audioDevices.set([]);
            return [];
        } finally {
            stream?.getTracks().forEach((track) => track.stop());
        }
    }

    private attachDeviceListener(): void {
        if (this.deviceListenerAttached || !navigator.mediaDevices) return;
        this.deviceListenerAttached = true;

        navigator.mediaDevices.addEventListener('devicechange', () => {
            void navigator.mediaDevices.enumerateDevices().then((devices) => {
                const audioInputs = devices.filter((d) => d.kind === 'audioinput');
                if (audioInputs.length > 0) {
                    this.audioDevices.set(audioInputs);
                }
            });
        });
    }

    public async beginRecording(deviceId?: string): Promise<boolean> {
        const resolvedDeviceId = deviceId ?? localStorage.getItem(SELECTED_MICROPHONE_STORAGE_KEY) ?? undefined;
        const streamBefore: MediaStream | null = this.wavRecorder.stream;

        try {
            const success = await this.wavRecorder.begin(resolvedDeviceId);
            if (!this.audioDevices().length) {
                const devices = await navigator.mediaDevices.enumerateDevices();
                this.audioDevices.set(devices.filter((d) => d.kind === 'audioinput'));
                this.isInitialized.set(true);
                this.attachDeviceListener();
            }
            return success;
        } catch (error) {
            console.error('Error initializing recording:', error);
            this.releaseUnfinishedBegin(streamBefore);
            return false;
        }
    }

    /**
     * wavtools' begin() keeps the stream it opened when a later step fails (its audio worklet does not load) and
     * stays 'ended', so end() cannot reach it: the microphone would stay on with nothing recording.
     * Only the stream this begin() opened is stopped: the one wavtools holds now that it did not hold before the call
     * (`streamBefore`). When getUserMedia itself failed, the call opened nothing and the stream held is not its own.
     */
    private releaseUnfinishedBegin(streamBefore: MediaStream | null): void {
        if (this.wavRecorder.getStatus() !== 'ended') return;
        const stream: MediaStream | null = this.wavRecorder.stream;
        if (!stream || stream === streamBefore) return;
        stream.getTracks().forEach((track) => track.stop());
        this.wavRecorder.stream = null;
    }

    public startRecording(
        audioCallback?: (data: RecordedAudioChunk) => void,
        chunkSize: number = 8192
    ): Promise<boolean> {
        void chunkSize;
        this.isRecording.set(true);
        this.isPaused.set(false);

        const status: 'ended' | 'paused' | 'recording' = this.wavRecorder.getStatus();
        if (status === 'recording') {
            return Promise.resolve(true);
        }

        const handOn = audioCallback ?? (() => undefined);
        // A fresh resampler per recording: its state belongs to one continuous stream.
        const resampler = new PcmResampler(this.wavRecorder.getSampleRate());
        const processChunk = (chunk: WavtoolsChunk): void => {
            const mono = chunk.mono instanceof ArrayBuffer ? new Int16Array(chunk.mono) : chunk.mono;
            handOn({ mono: resampler.process(mono) });
        };

        return this.wavRecorder
            .record(processChunk, 8192)
            .then((success) => success)
            .catch((error) => {
                console.error('Error starting recording:', error);
                this.isRecording.set(false);
                return false;
            });
    }

    public pauseRecording(): Promise<boolean> {
        if (this.wavRecorder.getStatus() === 'recording') {
            return this.wavRecorder
                .pause()
                .then((success) => {
                    if (success) {
                        this.isPaused.set(true);
                        this.isRecording.set(false);
                    }
                    return success;
                })
                .catch((error) => {
                    console.error('Error pausing recording:', error);
                    return false;
                });
        }
        return Promise.resolve(false);
    }

    public stopRecording(): Promise<boolean> {
        this.isRecording.set(false);
        this.isPaused.set(false);
        // A chat started by typing never opens the microphone until the user unmutes: nothing to stop.
        if (this.wavRecorder.getStatus() === 'ended') {
            return Promise.resolve(true);
        }
        // end() stops the tracks only after the worklet answers; if it fails, the microphone is released here.
        const stream: MediaStream | null = this.wavRecorder.stream;
        return this.wavRecorder
            .end()
            .then(() => true)
            .catch((error) => {
                console.error('Error stopping recording:', error);
                stream?.getTracks().forEach((track) => track.stop());
                return false;
            });
    }

    public clearRecording(): Promise<boolean> {
        return this.wavRecorder
            .clear()
            .then((success) => success)
            .catch((error) => {
                console.error('Error clearing recording:', error);
                return false;
            });
    }

    public getStatus(): 'ended' | 'recording' | 'paused' {
        return this.wavRecorder.getStatus();
    }

    public getFrequencyData(
        analysisType: 'frequency' | 'music' | 'voice' = 'frequency',
        minDecibels: number = -100,
        maxDecibels: number = -30
    ): AudioAnalysisOutputType {
        return this.wavRecorder.getFrequencies(analysisType, minDecibels, maxDecibels);
    }
}
