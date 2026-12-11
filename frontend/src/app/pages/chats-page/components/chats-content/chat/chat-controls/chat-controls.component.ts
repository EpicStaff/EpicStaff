import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { CollapseOnOverflowDirective, TooltipWhenCollapsedDirective } from '@shared/directives';
import { from, Observable, of } from 'rxjs';
import { finalize, map, switchMap } from 'rxjs/operators';

import { ToastService } from '../../../../../../services/notifications';
import { ConnectionResult, ConsoleService } from '../../../../services/console.service';
import { WavRecorderService } from '../../../../services/wav-recorder.service';
import { MicrophoneSelectorComponent } from './microphone-selector/microphone-selector.component';
import { VoiceVisualizerComponent } from './voice-visualizer/voice-visualizer.component';

type ChatControlsFocusTarget = 'recording-controls' | 'start-speaking' | 'message';

const MICROPHONE_PERMISSION_MESSAGE = 'Microphone permission is required to start speaking';

@Component({
    selector: 'app-chat-controls',
    imports: [
        FormsModule,
        MicrophoneSelectorComponent,
        VoiceVisualizerComponent,
        AppSvgIconComponent,
        MatTooltip,
        CollapseOnOverflowDirective,
        TooltipWhenCollapsedDirective,
    ],
    templateUrl: './chat-controls.component.html',
    styleUrls: ['./chat-controls.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatControlsComponent implements OnInit {
    // Each control set replaces the other, and keyboard mode adds the message field: the focus follows to the new
    // set instead of falling to the page.
    private readonly startSpeakingButton = viewChild<ElementRef<HTMLButtonElement>>('startSpeakingButton');
    private readonly keyboardToggle = viewChild<ElementRef<HTMLButtonElement>>('keyboardToggle');
    private readonly messageInput = viewChild<ElementRef<HTMLTextAreaElement>>('messageInput');

    // Use signals for reactive state management
    isKeyboardMode = signal<boolean>(false);
    isMicrophoneMuted = signal<boolean>(false);
    isConnecting = signal<boolean>(false);
    isRecorderInitialized = signal<boolean>(false);
    // An unmute waits for the permission prompt; a second one would open the microphone a second time.
    private readonly isUnmuting = signal<boolean>(false);
    private readonly pendingFocus = signal<ChatControlsFocusTarget | null>(null);

    // Shown while the agent waits for its wake word; the server decides when that is.
    protected readonly wakeWordHint = computed(() => {
        const chatMode = this.consoleService.chatMode();
        if (chatMode?.mode !== 'listen' || !chatMode.wake_word) return null;
        return `Say "${chatMode.wake_word}" to start talking to the agent.`;
    });

    private readonly movePendingFocus = effect(() => {
        const target = this.pendingFocus();
        if (target === null) return;
        const element = {
            'recording-controls': this.keyboardToggle(),
            'start-speaking': this.startSpeakingButton(),
            message: this.messageInput(),
        }[target];
        if (!element) return;
        element.nativeElement.focus();
        this.pendingFocus.set(null);
    });

    messageText = '';

    readonly consoleService = inject(ConsoleService);
    wavRecorderService = inject(WavRecorderService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        effect(() => {
            this.isRecorderInitialized.set(this.wavRecorderService.isInitialized());
        });
    }

    ngOnInit(): void {
        this.updateMicrophoneState();
    }

    // Muted unless recording: after a text-only start the microphone is not even open.
    private updateMicrophoneState(): void {
        this.isMicrophoneMuted.set(this.wavRecorderService.getStatus() !== 'recording');
    }

    /**
     * Request mic under this click first, then connect. Otherwise validation
     * errors (e.g. missing transcription) abort before any permission prompt.
     */
    onStartSpeaking(): void {
        if (!this.canStartSpeaking()) {
            return;
        }

        this.pendingFocus.set('recording-controls');

        this.connect(
            from(this.wavRecorderService.ensureDevicesReady()).pipe(
                switchMap((devices) => {
                    if (!devices.length) {
                        this.toastService.warning(MICROPHONE_PERMISSION_MESSAGE);
                        return of<ConnectionResult>({
                            success: false,
                            error: new Error('Microphone permission denied'),
                        });
                    }
                    return this.consoleService.connectConversation();
                })
            )
        );
    }

    /**
     * Connects without the microphone: the message field takes the focus and the microphone stays muted until
     * the user unmutes it, which is when the browser first asks for it.
     */
    onStartTyping(): void {
        if (!this.canStartSpeaking()) {
            return;
        }

        this.isKeyboardMode.set(true);
        this.pendingFocus.set('message');
        this.connect(this.consoleService.connectConversation({ audio: false }));
    }

    /**
     * Start Speaking is always available while idle — mic permission is requested
     * on click (or devices are already known if permission was previously granted).
     */
    canStartSpeaking(): boolean {
        return !this.isConnecting();
    }

    /**
     * Toggle microphone mute state
     */
    toggleRecording(): void {
        if (this.isMicrophoneMuted()) {
            this.unmuteMicrophone();
        } else {
            // Pause recording
            this.wavRecorderService.pauseRecording().then((success) => {
                if (success) {
                    this.isMicrophoneMuted.set(true);
                }
            });
        }
    }

    /**
     * Stop the conversation
     */
    async stopConversation(): Promise<void> {
        try {
            const result = await this.consoleService.disconnectConversation();
            if (result) {
            } else {
                console.warn('Disconnection completed with issues');
            }
        } catch (error) {
            console.error('Error disconnecting conversation:', error);
        }

        // Reset UI state
        this.isKeyboardMode.set(false);
        this.isMicrophoneMuted.set(false);
        this.pendingFocus.set('start-speaking');
    }

    /**
     * Toggle between keyboard and microphone input modes
     */
    toggleInputMode(): void {
        const newKeyboardMode = !this.isKeyboardMode();
        this.isKeyboardMode.set(newKeyboardMode);

        if (newKeyboardMode) {
            this.pendingFocus.set('message');
            // Switching to keyboard mode - pause microphone if active
            if (!this.isMicrophoneMuted()) {
                this.wavRecorderService.pauseRecording().then((success) => {
                    if (success) {
                        this.isMicrophoneMuted.set(true);
                    }
                });
            }
        } else {
            // Switching to microphone mode - resume if muted
            if (this.isMicrophoneMuted()) {
                this.unmuteMicrophone();
            }
        }
    }

    /**
     * Send a text message
     */
    sendMessage(): void {
        if (this.messageText.trim()) {
            this.consoleService.sendTextMessage(this.messageText);

            // Clear the input after sending
            this.messageText = '';
        }
    }

    /**
     * Check if the conversation is set up and ready
     */
    public get isConversationSetuped(): boolean {
        return this.consoleService.isClientConnected() && this.consoleService.isConversationConnected();
    }

    private connect(connection: Observable<ConnectionResult>): void {
        this.isConnecting.set(true);
        connection.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (result) => {
                this.isConnecting.set(false);
                if (result.success) {
                    this.updateMicrophoneState();
                } else {
                    this.isKeyboardMode.set(false);
                    this.pendingFocus.set(null);
                    console.error('Failed to connect conversation:', result.error);
                }
            },
            error: (error) => {
                this.isConnecting.set(false);
                this.isKeyboardMode.set(false);
                this.pendingFocus.set(null);
                console.error('Error connecting conversation:', error);
            },
        });
    }

    /**
     * Resumes the microphone. If it was never opened (a chat started by typing), the permission is asked under
     * this click first; refused, the session stays connected and muted.
     */
    private unmuteMicrophone(): void {
        if (this.isUnmuting()) {
            return;
        }
        this.isUnmuting.set(true);

        const permission: Observable<boolean> =
            this.wavRecorderService.getStatus() === 'ended'
                ? from(this.wavRecorderService.ensureDevicesReady()).pipe(map((devices) => devices.length > 0))
                : of(true);

        permission
            .pipe(
                switchMap((granted) => (granted ? from(this.consoleService.resumeRecording()) : of(false))),
                finalize(() => this.isUnmuting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((success) => {
                if (success) {
                    this.isMicrophoneMuted.set(false);
                } else if (this.isConversationSetuped) {
                    // Refused at the device check or, with the devices already known, when the microphone opens.
                    // An ended conversation needs no prompt to allow the microphone.
                    this.toastService.warning(MICROPHONE_PERMISSION_MESSAGE);
                }
            });
    }
}
