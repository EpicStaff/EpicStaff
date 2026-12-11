import { HttpClient, HttpHeaders } from '@angular/common/http';
import { DestroyRef, inject, Injectable, OnDestroy, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { extractServerMessage } from '@shared/utils';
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
import { WavRecorderService } from './wav-recorder.service';

export interface ConnectionResult {
    success: boolean;
    error?: Error;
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

    // Signals
    public items = signal<ItemType[]>([]);
    public isConnected = signal<boolean>(false);
    public currentVoice = signal<string>('verse');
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

    private connectToRealtime(connectionKey: string): void {
        // A client replaced without a disconnect must not keep its subscriptions.
        this.connectionEnd$.next();
        this.client = new RealtimeClient({
            url: this.configService.realtimeApiUrl,
            dangerouslyAllowAPIKeyInBrowser: false,
            connectionKey,
            token: this.authService.getAccessToken() ?? undefined,
        });
        this.setupClient();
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

                    this.connectToRealtime(response.connection_key);
                    this.updateItems();

                    // Begin a sequence of initialization steps
                    return this.initializeServices(options);
                }),
                // Return success result
                map((): ConnectionResult => ({ success: true })),
                // Handle errors and return failure result
                catchError((error: Error) => {
                    this.connectionError$.next(error);
                    this.cleanupAfterFailedConnection();
                    // What the server said, e.g. a run refused because it uses a suspended plugin.
                    const backendMessage = extractServerMessage(error);
                    const message = backendMessage?.includes('conflicting RAG configs')
                        ? "Conflict: the agent's surfaces use the same collection with different RAG settings."
                        : (backendMessage ?? 'Failed to start the realtime conversation');
                    this.toastService.error(message);
                    return of<ConnectionResult>({ success: false, error });
                })
            );
    }

    // Add this property to your class
    private savedAudioCallback: ((data: { mono: Int16Array; raw: Int16Array }) => void) | null = null;

    // Add this helper method
    private getAudioCallback(): (data: { mono: Int16Array; raw: Int16Array }) => void {
        if (!this.savedAudioCallback) {
            this.savedAudioCallback = (data: { mono: Int16Array; raw: Int16Array }) => {
                if (this.client) {
                    this.client.appendInputAudio(data.mono);
                }
            };
        }
        return this.savedAudioCallback;
    }

    /**
     * Initialize all services needed for the conversation; without audio the microphone stays untouched.
     * @returns Observable that completes when all services are initialized
     */
    private initializeServices(options: ConnectConversationOptions): Observable<void> {
        const microphoneReady = options.audio ? from(this.wavRecorderService.beginRecording()) : of(false);
        return microphoneReady.pipe(
            // Connect player
            switchMap(() => from(this.wavStreamPlayerService.connect())),
            // Connect client
            switchMap(() => {
                if (!this.client) {
                    throw new Error('Client is not initialized');
                }
                return from(this.client.connect());
            }),
            // Update status
            tap(() => {
                this.isClientConnected.set(true);
            }),
            // Start recording with saved callback
            switchMap(() => {
                if (!options.audio) {
                    return of(false);
                }
                return from(this.wavRecorderService.startRecording(this.getAudioCallback(), 8192));
            }),
            // Update status
            tap(() => {
                this.isConversationConnected.set(true);
                this.isConnected.set(true);
            }),
            // Return void for simple typing
            map(() => void 0)
        );
    }

    /**
     * Resumes the microphone; after a text-only start it opens it first, which is when the browser asks for it.
     */
    public async resumeRecording(): Promise<boolean> {
        const client = this.client;
        if (!client) {
            return false;
        }
        if (this.wavRecorderService.getStatus() === 'ended') {
            const begun = await this.wavRecorderService.beginRecording();
            if (!begun) {
                return false;
            }
            // The permission prompt can stay open while the conversation ends or another one starts: the
            // microphone opened for that conversation is closed again instead of feeding the next one.
            if (this.client !== client || !this.isConversationConnected()) {
                await this.wavRecorderService.stopRecording();
                return false;
            }
        }
        return this.wavRecorderService.startRecording(this.getAudioCallback(), 8192);
    }

    private cleanupAfterFailedConnection(): void {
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

        this.isClientConnected.set(false);
        this.isConversationConnected.set(false);
        this.isConnected.set(false);
        this.chatMode.set(null);

        // Attempt to stop recording if it was started
        this.wavRecorderService.stopRecording().catch((error) => {
            console.error('Error stopping recorder during cleanup:', error);
        });
    }

    async disconnectConversation(): Promise<boolean> {
        if (!this.isConversationConnected() || this.isDisconnecting) return true;

        this.isDisconnecting = true;

        try {
            // Stop recording first
            await this.wavRecorderService.stopRecording();

            // Then interrupt player
            if (this.wavStreamPlayerService) {
                const interruptResult = await this.wavStreamPlayerService.interrupt();

                // Check if we need to cancel the response based on the interrupt result
                if (interruptResult?.trackId && this.client) {
                    const { trackId, offset } = interruptResult;
                    this.client.cancelResponse(trackId, offset);
                }
            }

            // Disconnect client
            if (this.client) {
                this.client.disconnect();
                this.items.set([]);
                this.client.reset();
                this.client = null;
            }

            // Update connection states
            this.isClientConnected.set(false);
            this.isConversationConnected.set(false);
            this.isConnected.set(false);
            this.chatMode.set(null);

            return true;
        } catch (error) {
            console.error('Error disconnecting conversation:', error);
            // Even on error, we should reset our state
            this.isClientConnected.set(false);
            this.isConversationConnected.set(false);
            this.isConnected.set(false);
            this.chatMode.set(null);
            return false;
        } finally {
            this.connectionEnd$.next();
            this.isDisconnecting = false;
        }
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
    resumeAudioStream(): void {
        if (!this.client) return;

        this.wavRecorderService.startRecording((data: { mono: Int16Array; raw: Int16Array }) => {
            if (this.client) {
                this.client.appendInputAudio(data.mono);
            }
        }, 8192);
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
