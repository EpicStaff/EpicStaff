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
import { chatSendKeyLabel, isChatSendKeydown } from '@shared/utils';
import { from, Observable, of } from 'rxjs';
import { finalize, map, switchMap } from 'rxjs/operators';

import { PLATFORM_IS_MAC } from '../../../../../../core/services/platform-is-mac.token';
import { UserPreferencesService } from '../../../../../../services/auth/user-preferences.service';
import { ToastService } from '../../../../../../services/notifications';
import { ConnectionResult, ConsoleService } from '../../../../services/console.service';
import { WavRecorderService } from '../../../../services/wav-recorder.service';
import { MicrophoneSelectorComponent } from './microphone-selector/microphone-selector.component';
import { VoiceVisualizerComponent } from './voice-visualizer/voice-visualizer.component';

type ChatControlsFocusTarget = 'recording-controls' | 'start-speaking' | 'message';

const MICROPHONE_PERMISSION_MESSAGE = 'Microphone permission is required to start speaking';
/** A switch runs with the permission already given: the picked device is busy or was unplugged. */
const MICROPHONE_SWITCH_FAILED_MESSAGE = 'Could not open the selected microphone.';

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
    /** The floating bar itself: the host has no height, the bar inside is positioned absolutely over the chat. */
    readonly controlsBar = viewChild.required<ElementRef<HTMLElement>>('controlsBar');
    // Each control set replaces the other, and keyboard mode adds the message field: the focus follows to the new
    // set instead of falling to the page.
    private readonly startSpeakingButton = viewChild<ElementRef<HTMLButtonElement>>('startSpeakingButton');
    private readonly keyboardToggle = viewChild<ElementRef<HTMLButtonElement>>('keyboardToggle');
    private readonly messageInput = viewChild<ElementRef<HTMLTextAreaElement>>('messageInput');

    // Use signals for reactive state management
    isKeyboardMode = signal<boolean>(false);
    isMicrophoneMuted = signal<boolean>(false);
    /** The start button the user clicked, while its conversation connects; the other one is only locked. */
    protected readonly connectingVia = signal<'speaking' | 'typing' | null>(null);
    readonly isConnecting = computed(() => this.connectingVia() !== null);
    // An unmute waits for the permission prompt; a second one would open the microphone a second time.
    private readonly isUnmuting = signal<boolean>(false);
    private readonly pendingFocus = signal<ChatControlsFocusTarget | null>(null);
    protected readonly sendTooltip = computed(
        () => `Send message (${chatSendKeyLabel(this.userPreferences.chatSendKey(), this.isMac)})`
    );

    protected readonly startSpeakingLabel = computed(() =>
        this.connectingVia() === 'speaking' ? 'Connecting...' : 'Start Speaking'
    );
    protected readonly startTypingLabel = computed(() =>
        this.connectingVia() === 'typing' ? 'Connecting...' : 'Type instead'
    );

    // Shown while the agent waits for its wake word, spoken or typed; the server decides when that is.
    protected readonly wakeWordHint = computed(() => {
        const chatMode = this.consoleService.chatMode();
        if (chatMode?.mode !== 'listen' || !chatMode.wake_word) return null;
        return `Say or type "${chatMode.wake_word}" to start talking to the agent.`;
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
    private readonly userPreferences = inject(UserPreferencesService);
    private readonly isMac = inject(PLATFORM_IS_MAC);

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
            'speaking',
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
        this.connect('typing', this.consoleService.connectConversation({ audio: false }));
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
            this.consoleService.pauseRecording().then((success) => {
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
                this.consoleService.pauseRecording().then((success) => {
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

    // Any other Enter is left to the field, which adds a line.
    protected onMessageKeydown(event: KeyboardEvent): void {
        if (!isChatSendKeydown(event, this.userPreferences.chatSendKey())) return;
        event.preventDefault();
        this.sendMessage();
    }

    /**
     * Moves a running conversation to the microphone just picked. The switch is queued with the mutes and unmutes, so
     * a mute clicked during it is applied after it; the mute button then shows what the microphone does (a failed
     * switch leaves it released). Outside a conversation the pick is only saved, for the next start.
     */
    protected onMicrophoneChanged(deviceId: string): void {
        if (!this.isConversationSetuped) {
            return;
        }
        from(this.consoleService.switchMicrophone(deviceId))
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((success) => {
                this.updateMicrophoneState();
                if (!success && this.isConversationSetuped) {
                    this.toastService.warning(MICROPHONE_SWITCH_FAILED_MESSAGE);
                }
            });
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

    private connect(via: 'speaking' | 'typing', connection: Observable<ConnectionResult>): void {
        this.connectingVia.set(via);
        connection.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (result) => {
                this.connectingVia.set(null);
                if (result.success) {
                    this.updateMicrophoneState();
                } else {
                    this.isKeyboardMode.set(false);
                    this.pendingFocus.set(null);
                    console.error('Failed to connect conversation:', result.error);
                }
            },
            error: (error) => {
                this.connectingVia.set(null);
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
