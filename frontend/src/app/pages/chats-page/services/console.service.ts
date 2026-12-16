import { HttpClient, HttpHeaders } from '@angular/common/http';
import { DestroyRef, inject, Injectable, OnDestroy, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { extractServerMessage, isSpendLimitRefusal } from '@shared/utils';
import { EMPTY, from, fromEvent, Observable, of, Subject } from 'rxjs';
import { catchError, delay, map, switchMap, takeUntil, tap } from 'rxjs/operators';

import { AuthService } from '../../../services/auth/auth.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import type { InputTextContentType, ItemType } from '../libs/openai/client';
// @ts-ignore
import { RealtimeClient } from '../libs/openai/client';
import { chatAgentRealtimeConfigId, InitRealtimePayload, toInitRealtimePayload } from '../models/chat-agent.model';
import { ChatModeUpdatedEvent, ConnectConversationOptions } from '../models/chat-mode.model';
import { ChatsService } from './chats.service';
import { WavStreamPlayerService } from './wav-player.service';
import { RecordedAudioChunk, WavRecorderService } from './wav-recorder.service';

export interface ConnectionResult {
    success: boolean;
    error?: Error;
}

/** A start that a disconnect or a newer start overtook while it connected; its connection is already closed again. */
class ConnectionAbandonedError extends Error {
    constructor() {
        super('The conversation was ended or restarted while it connected');
    }
}

@Injectable({
    providedIn: 'root',
})
export class ConsoleService implements OnDestroy {
    private get apiUrl(): string {
        return this.configService.apiUrl + 'init-realtime/';
    }
    private headers = new HttpHeaders({
        'Content-Type': 'application/json',
    });

    private client!: RealtimeClient | null;
    private destroyRef = inject(DestroyRef);
    private isDisconnecting = false;
    /** Counts starts and disconnects, so a start can tell that one came after it while it was connecting. */
    private connectionAttempt = 0;

    // Signals
    public items = signal<ItemType[]>([]);
    public isConnected = signal<boolean>(false);
    public isClientConnected = signal<boolean>(false);
    public isConversationConnected = signal<boolean>(false);
    /** The latest `chat_mode.updated` from the realtime service; null while not connected or before the first one. */
    public chatMode = signal<ChatModeUpdatedEvent | null>(null);

    // Subjects
    private connectionError$ = new Subject<Error>();
    /** Fires when the current client's connection ends; it ends that client's event subscriptions. */
    private connectionEnd$ = new Subject<void>();

    constructor(
        private http: HttpClient,
        private chatsService: ChatsService,
        private toastService: ToastService,
        private configService: ConfigService,
        private authService: AuthService,
        private wavRecorderService: WavRecorderService,
        private wavStreamPlayerService: WavStreamPlayerService
    ) {
        this.connectionError$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((error) => {
            console.error('Connection error:', error);
            this.isConnected.set(false);
        });
    }

    ngOnDestroy(): void {
        this.disconnectConversation();
        this.connectionError$.complete();
        this.connectionEnd$.next();
        this.connectionEnd$.complete();
    }

    private connectToRealtime(connectionKey: string): RealtimeClient {
        // A client replaced without a disconnect must not keep its subscriptions.
        this.connectionEnd$.next();
        const client = new RealtimeClient({
            url: this.configService.realtimeApiUrl,
            dangerouslyAllowAPIKeyInBrowser: false,
            connectionKey,
            token: this.authService.getAccessToken() ?? undefined,
        });
        this.client = client;
        this.setupClient();
        return client;
    }

    /**
     * Connects to a conversation
     * @param options - `audio: false` connects without opening the microphone; it opens on the first unmute
     * @returns Observable<ConnectionResult> - Observable that emits the connection result
     */
    connectConversation(options: ConnectConversationOptions = { audio: true }): Observable<ConnectionResult> {
        if (this.isClientConnected() || this.isConversationConnected()) {
            // First disconnect if already connected
            this.disconnectConversation();
            // Add slight delay to ensure clean state before reconnecting
            return of(null).pipe(
                delay(300),
                switchMap((): Observable<ConnectionResult> => this.initiateConnection(options))
            );
        } else {
            return this.initiateConnection(options);
        }
    }

    /**
     * Internal method to handle the connection process
     * @returns Observable<ConnectionResult>
     */
    private initiateConnection(options: ConnectConversationOptions): Observable<ConnectionResult> {
        const selected = this.chatsService.selectedChatAgent$();

        if (!selected) {
            this.toastService.warning('No agent is selected');
            return of<ConnectionResult>({
                success: false,
                error: new Error('No agent selected'),
            });
        }

        if (!chatAgentRealtimeConfigId(selected)) {
            this.toastService.warning('The selected agent does not have Realtime LLM specified');
            return of<ConnectionResult>({
                success: false,
                error: new Error('No Realtime LLM specified'),
            });
        }

        const attempt = ++this.connectionAttempt;
        const payload: InitRealtimePayload = toInitRealtimePayload(selected);
        return this.http
            .post<{ connection_key: string }>(this.apiUrl, payload, {
                headers: this.headers,
            })
            .pipe(
                delay(200),
                takeUntilDestroyed(this.destroyRef),

                switchMap((response) => {
                    if (!response.connection_key) {
                        throw new Error('connection_key is missing in the response');
                    }
                    return from(this.openConversation(response.connection_key, attempt, options));
                }),
                // Return success result
                map((): ConnectionResult => ({ success: true })),
                // Handle errors and return failure result
                catchError((error: Error) => {
                    // Already closed (or never opened: the HTTP call failed after it was overtaken), and the
                    // disconnect or the newer start owns the state now: nothing to report or clean up.
                    if (error instanceof ConnectionAbandonedError || this.connectionAttempt !== attempt) {
                        return of<ConnectionResult>({ success: false, error });
                    }
                    this.connectionError$.next(error);
                    void this.cleanupAfterFailedConnection();
                    // What the server said, e.g. a run refused because it uses a suspended plugin.
                    const backendMessage = extractServerMessage(error);
                    const message = backendMessage?.includes('conflicting RAG configs')
                        ? "Conflict: the agent's surfaces use the same collection with different RAG settings."
                        : (backendMessage ?? 'Failed to start the realtime conversation');
                    this.toastService.error(message, undefined, undefined, { fullText: isSpendLimitRefusal(error) });
                    return of<ConnectionResult>({ success: false, error });
                })
            );
    }

    /**
     * The last queued microphone change (a switch, a mute, an unmute); the next one waits for it, so the changes reach
     * the microphone in the order the user made them and the last one wins.
     */
    private microphoneChange: Promise<unknown> = Promise.resolve();

    // Add this property to your class
    private savedAudioCallback: ((data: RecordedAudioChunk) => void) | null = null;

    // Add this helper method
    private getAudioCallback(): (data: RecordedAudioChunk) => void {
        if (!this.savedAudioCallback) {
            this.savedAudioCallback = (data: RecordedAudioChunk) => {
                if (this.client) {
                    this.client.appendInputAudio(data.mono);
                }
            };
        }
        return this.savedAudioCallback;
    }

    /**
     * Moves the conversation to another microphone. A recording one is closed and opened again on `deviceId`, then
     * hands its audio on as before; a paused one is closed, so the next unmute opens the one picked (it reads the saved
     * choice); a closed one stays closed. Queued with the mutes and unmutes (queueMicrophoneChange).
     * Resolves false when the new microphone cannot be opened (the old one is released by then) or the conversation
     * ended or was replaced first.
     */
    public switchMicrophone(deviceId: string): Promise<boolean> {
        return this.queueMicrophoneChange((attempt) => this.moveRecordingTo(deviceId, attempt));
    }

    /** Mutes the microphone after the changes queued before it; resolves false when it was not recording. */
    public pauseRecording(): Promise<boolean> {
        return this.queueMicrophoneChange(() => this.wavRecorderService.pauseRecording());
    }

    /**
     * Resumes the microphone after the changes queued before it; after a text-only start it opens it first, which is
     * when the browser asks for it.
     */
    public resumeRecording(): Promise<boolean> {
        return this.queueMicrophoneChange((attempt) => this.record(attempt));
    }

    /**
     * Runs `change` once the changes queued before it have finished. It gets the conversation of the moment it was
     * asked for (its connection attempt): a disconnect or a newer start before or while it runs makes it give up.
     */
    private queueMicrophoneChange(change: (attempt: number) => Promise<boolean>): Promise<boolean> {
        const attempt = this.connectionAttempt;
        const changed = this.microphoneChange.then(() => change(attempt));
        this.microphoneChange = changed.catch(() => false);
        return changed;
    }

    /**
     * Records from the microphone, opening it first when it is closed.
     * @param attempt - the conversation this recording is for; once it is over, whatever was opened is closed again
     * @param deviceId - the microphone to open when it is closed; the saved choice when omitted
     */
    private async record(attempt: number, deviceId?: string): Promise<boolean> {
        const client = this.client;
        if (!client || this.isRecordingOvertaken(client, attempt)) {
            return false;
        }
        if (this.wavRecorderService.getStatus() === 'ended') {
            const begun = await this.wavRecorderService.beginRecording(deviceId);
            if (!begun) {
                return false;
            }
            // The permission prompt can stay open while the conversation ends or another one starts: the
            // microphone opened for that conversation is closed again instead of feeding the next one.
            if (this.isRecordingOvertaken(client, attempt)) {
                await this.wavRecorderService.stopRecording();
                return false;
            }
        }
        const started = await this.wavRecorderService.startRecording(this.getAudioCallback(), 8192);
        // A disconnect that came while it started has already stopped the microphone, or is stopping it: a recording
        // started after that would keep it on with no conversation.
        if (!started || this.isRecordingOvertaken(client, attempt)) {
            // Open but not recording would keep the browser's microphone indicator on for nothing.
            await this.wavRecorderService.stopRecording();
            return false;
        }
        return true;
    }

    /**
     * A disconnect or a newer start came after `attempt`, or `client` is no longer the conversation's. The connection
     * attempt changes first, as the disconnect begins; the client and the status only once it has finished.
     */
    private isRecordingOvertaken(client: RealtimeClient, attempt: number): boolean {
        return this.connectionAttempt !== attempt || this.client !== client || !this.isConversationConnected();
    }

    private async moveRecordingTo(deviceId: string, attempt: number): Promise<boolean> {
        // The disconnect releases the microphone itself.
        if (this.connectionAttempt !== attempt) {
            return false;
        }
        const status = this.wavRecorderService.getStatus();
        if (status === 'ended') {
            return true;
        }
        await this.wavRecorderService.stopRecording();
        if (status === 'paused') {
            return true;
        }
        return this.record(attempt, deviceId);
    }

    /**
     * Opens the conversation once the server has handed out its connection key: creates the client, opens the
     * microphone (only with audio), connects the player and the client, and starts recording. A disconnect or a newer
     * start can come during any of these steps; the start then stops at its next check and closes what it opened
     * (abandonIfOvertaken), as record() does for the microphone. One promise, not stream steps, so it reaches
     * its checks even when the caller unsubscribes mid-start (the chat closes and disconnects).
     */
    private async openConversation(
        connectionKey: string,
        attempt: number,
        options: ConnectConversationOptions
    ): Promise<void> {
        // Overtaken during the HTTP call: no client is created and the microphone is never asked for.
        if (this.connectionAttempt !== attempt) {
            throw new ConnectionAbandonedError();
        }
        const client = this.connectToRealtime(connectionKey);
        this.updateItems();

        try {
            if (options.audio) {
                // The permission prompt can stay open for as long as the user takes to answer it.
                await this.wavRecorderService.beginRecording();
                await this.abandonIfOvertaken(client, attempt);
            }
            await this.wavStreamPlayerService.connect();
            await this.abandonIfOvertaken(client, attempt);
            await client.connect();
            await this.abandonIfOvertaken(client, attempt);
            this.isClientConnected.set(true);

            if (options.audio) {
                await this.wavRecorderService.startRecording(this.getAudioCallback(), 8192);
                await this.abandonIfOvertaken(client, attempt);
            }
        } catch (error) {
            // A failed step of an overtaken start is not reported: the failure cleanup would hit the newer state.
            if (!(error instanceof ConnectionAbandonedError)) {
                await this.abandonIfOvertaken(client, attempt);
            }
            throw error;
        }
        this.isConversationConnected.set(true);
        this.isConnected.set(true);
    }

    /**
     * Throws ConnectionAbandonedError when a disconnect or a newer start came after `attempt`, after closing `client`.
     * While `client` is still the current one, nothing newer has opened anything yet, so the start is cleaned up like a
     * failed one: the status and the chat mode are reset and the microphone is released. A newer start that already
     * replaced the client owns the status and the microphone, so they are left to it.
     */
    private async abandonIfOvertaken(client: RealtimeClient, attempt: number): Promise<void> {
        if (this.client === client && this.connectionAttempt === attempt) {
            return;
        }
        if (this.client === client) {
            await this.cleanupAfterFailedConnection();
        } else {
            client.disconnect();
        }
        throw new ConnectionAbandonedError();
    }

    /** Closes the current client, resets the status and releases the microphone; resolves once it is released. */
    private async cleanupAfterFailedConnection(): Promise<void> {
        // Clean up any resources that might have been initialized
        if (this.client) {
            try {
                this.client.disconnect();
                this.client = null;
            } catch (error) {
                console.error('Error cleaning up client:', error);
            }
        }
        this.connectionEnd$.next();

        this.items.set([]);
        this.isClientConnected.set(false);
        this.isConversationConnected.set(false);
        this.isConnected.set(false);
        this.chatMode.set(null);

        // Stops the microphone if it was opened; a no-op when it never was (a chat started by typing).
        try {
            await this.wavRecorderService.stopRecording();
        } catch (error) {
            console.error('Error stopping recorder during cleanup:', error);
        }
    }

    async disconnectConversation(): Promise<boolean> {
        // A start still in progress is overtaken: it stops at its next check and closes what it opened
        // (openConversation). So is a queued or running microphone change (record()). It is not waited for: it can be
        // waiting on a permission prompt, which would hold the end for as long as the prompt stays open.
        this.connectionAttempt++;
        if (!this.isConversationConnected() || this.isDisconnecting) return true;

        this.isDisconnecting = true;
        // The client this disconnect ends; a start that comes during the awaits below replaces this.client.
        const client = this.client;

        try {
            // Stop recording first
            await this.wavRecorderService.stopRecording();

            // Then interrupt player
            if (this.wavStreamPlayerService) {
                const interruptResult = await this.wavStreamPlayerService.interrupt();

                // Check if we need to cancel the response based on the interrupt result
                if (interruptResult?.trackId && client) {
                    const { trackId, offset } = interruptResult;
                    client.cancelResponse(trackId, offset);
                }
            }

            // Disconnect client
            if (client) {
                client.disconnect();
                client.reset();
                if (this.client === client) {
                    this.items.set([]);
                    this.client = null;
                }
            }

            this.resetConnectionStateUnlessReplaced(client);
            return true;
        } catch (error) {
            console.error('Error disconnecting conversation:', error);
            // Even on error, we should reset our state
            this.resetConnectionStateUnlessReplaced(client);
            return false;
        } finally {
            // A newer client keeps its event subscriptions.
            if (this.client === client || this.client === null) {
                this.connectionEnd$.next();
            }
            this.isDisconnecting = false;
        }
    }

    /** A newer start that replaced the client during a disconnect owns the status, so it is left as it is. */
    private resetConnectionStateUnlessReplaced(client: RealtimeClient | null): void {
        if (this.client !== client && this.client !== null) return;
        this.isClientConnected.set(false);
        this.isConversationConnected.set(false);
        this.isConnected.set(false);
        this.chatMode.set(null);
    }

    deleteConversationItem(id: string): void {
        if (!this.client || !id) {
            console.warn('Cannot delete item: Client not connected or invalid ID');
            return;
        }

        this.client.deleteItem(id);
        of(null)
            .pipe(
                delay(100),
                tap(() => this.updateItems())
            )
            .subscribe();
    }

    //   private updateItems(): void {
    //     if (this.client) {
    //       this.items.set(this.client.conversation.getItems());
    //     }
    //   }
    private updateItems(): void {
        if (this.client) {
            // Get all items from the conversation
            const allItems = this.client.conversation.getItems();

            // Create a map to store call_ids of wikipedia and knowledge_tool function calls
            const toolCallIds = new Set<string>();

            // First pass: identify all call_ids from wikipedia or knowledge_tool function calls
            allItems.forEach((item) => {
                if (item.type === 'function_call' && item.name === 'stop_agent_tool') {
                    if (item.call_id) {
                        toolCallIds.add(item.call_id);
                    }
                }
            });

            // Second pass: filter out both the tool items and their outputs
            const filteredItems = allItems.filter((item) => {
                // Filter out wikipedia/knowledge_tool function calls
                if (item.type === 'function_call' && item.name === 'stop_agent_tool') {
                    return false;
                }

                // Filter out function_call_outputs that match the tool call_ids
                if (item.type === 'function_call_output' && item.call_id && toolCallIds.has(item.call_id)) {
                    return false;
                }

                return true;
            });

            // Set the filtered items
            this.items.set(filteredItems);
        } else {
            this.items.set([]);
        }
    }
    private setupClient(): void {
        if (!this.client) return;

        // Configure transcription
        this.client.updateSession({
            input_audio_transcription: { model: 'whisper-1' },
        });

        // Configure turn detection
        this.client.updateSession({
            turn_detection: { type: 'server_vad' },
        });

        // Error handling
        fromEvent(this.client, 'error')
            .pipe(takeUntil(this.connectionEnd$))
            .subscribe((event: unknown) => console.error('Client error:', event));

        // Interruption handling
        fromEvent(this.client, 'conversation.interrupted')
            .pipe(
                switchMap(async () => {
                    try {
                        const interruptResult = await this.wavStreamPlayerService.interrupt();
                        if (interruptResult?.trackId && this.client) {
                            const { trackId, offset } = interruptResult;
                            this.client.cancelResponse(trackId, offset);
                        }
                        return interruptResult;
                    } catch (error) {
                        console.error('Error interrupting conversation:', error);
                        throw error;
                    }
                }),
                catchError((error) => {
                    console.error('Error in interruption handler:', error);
                    return EMPTY;
                }),
                takeUntil(this.connectionEnd$)
            )
            .subscribe();

        // Whether the agent waits for its wake word; the chat shows a hint while it does.
        fromEvent<ChatModeUpdatedEvent>(this.client.realtime, 'server.chat_mode.updated')
            .pipe(takeUntil(this.connectionEnd$))
            .subscribe(({ type, mode, wake_word }) => this.chatMode.set({ type, mode, wake_word }));

        // Conversation updates
        fromEvent<{ item: { id: string }; delta: { audio?: Int16Array } | null }>(this.client, 'conversation.updated')
            .pipe(
                tap(({ item, delta }) => {
                    if (delta?.audio) {
                        this.wavStreamPlayerService.add16BitPCM(delta.audio, item.id);
                    }
                    this.updateItems();
                }),
                catchError((error) => {
                    console.error('Error updating conversation:', error);
                    return EMPTY;
                }),
                takeUntil(this.connectionEnd$)
            )
            .subscribe();

        this.updateItems();
    }

    /**
     * Sends a text message to the conversation
     * @param message - The text message to send
     * @returns boolean - Whether the message was sent successfully
     */
    async sendTextMessage(message: string): Promise<boolean> {
        if (!this.isConversationConnected() || !this.isClientConnected() || !this.client || !message) {
            console.warn('Cannot send message: Not connected or empty message');
            return false;
        }

        try {
            const content: InputTextContentType[] = [{ type: 'input_text', text: message }];
            // The realtime server requests the response for typed text itself; a response.create from here
            // would fail as "active response".
            this.client.realtime.send('conversation.item.create', {
                item: { type: 'message', role: 'user', content },
            });
            await this.wavStreamPlayerService.interrupt();

            return true;
        } catch (error) {
            console.error('Error sending message:', error);
            return false;
        }
    }
    /**
     * Gets stream frequency data for visualizations
     * @param analysisType - Type of analysis to perform
     * @param minDecibels - Minimum decibels for analysis
     * @param maxDecibels - Maximum decibels for analysis
     * @returns Analysis data from the stream player
     */
    public getStreamFrequencyData(
        analysisType: 'frequency' | 'music' | 'voice' = 'frequency',
        minDecibels: number = -100,
        maxDecibels: number = -30
    ) {
        return this.wavStreamPlayerService.getFrequencyData(analysisType, minDecibels, maxDecibels);
    }
}
