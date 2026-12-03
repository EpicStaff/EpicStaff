import { Component, computed, DestroyRef, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    ButtonComponent,
    ConfirmationDialogService,
    RadioButtonComponent,
    SelectComponent,
    SelectItem,
} from '@shared/components';
import {
    AVAILABLE_LANGUAGES,
    DEFAULT_REALTIME_STOP_PROMPT,
    DEFAULT_VOICE_BY_PROVIDER,
    DEFAULT_VOICE_PROVIDER,
} from '@shared/constants';
import { VoiceProvider } from '@shared/models';
import { RealtimeVoice, RealtimeVoicesService } from '@shared/services';

import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { ToastService } from '../../../../../../../services/notifications';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { SettingsResettableFieldComponent } from '../../settings-section/settings-resettable-field.component';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';
import { SettingsTextInputComponent, TextPreference } from '../../settings-section/settings-text-input.component';

/** The providers whose voice is picked from the list the server offers; an ElevenLabs voice is typed as its ID. */
type ListedVoiceProvider = Exclude<VoiceProvider, 'elevenlabs'>;

/**
 * A provider's voice in the one Voice row, named by the provider: a picker of the provider's voices, or a field the voice ID
 * is typed in. The field's own name (`fieldLabel`, the typed preference's `label`) says it is the provider's voice,
 * for its reset button and a screen reader.
 */
type VoiceRow =
    | {
          readonly kind: 'listed';
          readonly provider: ListedVoiceProvider;
          readonly label: string;
          readonly fieldLabel: string;
      }
    | {
          readonly kind: 'typed';
          readonly provider: 'elevenlabs';
          readonly label: string;
          readonly preference: TextPreference;
      };

/** The longest voice and stop word a realtime agent takes. */
const VOICE_MAX_LENGTH = 100;
const STOP_PROMPT_MAX_LENGTH = 255;

const VOICE_ROWS: readonly VoiceRow[] = [
    {
        kind: 'listed',
        provider: 'openai',
        label: 'OpenAI',
        fieldLabel: 'OpenAI voice',
    },
    {
        kind: 'typed',
        provider: 'elevenlabs',
        label: 'ElevenLabs',
        preference: {
            key: 'elevenlabs',
            label: 'ElevenLabs voice ID',
            appDefault: null,
            maxLength: VOICE_MAX_LENGTH,
            placeholder: 'Voice ID',
        },
    },
    {
        kind: 'listed',
        provider: 'gemini',
        label: 'Gemini',
        fieldLabel: 'Gemini voice',
    },
];

const STOP_PROMPT: TextPreference<'stop_prompt'> = {
    key: 'stop_prompt',
    label: 'Stop word',
    hint: 'Saying it stops a new voice agent',
    appDefault: DEFAULT_REALTIME_STOP_PROMPT,
    maxLength: STOP_PROMPT_MAX_LENGTH,
};

/**
 * Settings → Voice: what an agent's voice settings start with when voice is turned on for it. Its preferences are
 * stored in the `voice` section; "Reset to defaults" in the header clears them all at once.
 */
@Component({
    selector: 'app-voice-section',
    templateUrl: './voice-section.component.html',
    styleUrls: ['./voice-section.component.scss'],
    imports: [
        ButtonComponent,
        RadioButtonComponent,
        SelectComponent,
        SettingsResettableFieldComponent,
        SettingsRowComponent,
        SettingsSectionComponent,
        SettingsTextInputComponent,
    ],
})
export class VoiceSectionComponent {
    private readonly providerPicker = viewChild.required<RadioButtonComponent>('providerPicker');

    // Declared first: the fields below read them as they are created.
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly voicesService = inject(RealtimeVoicesService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    protected readonly voice = this.preferencesService.section('voice');
    /** The voices the user set, per provider; a provider left out follows the app default. */
    protected readonly ownVoices = computed(() => this.voice().voice_by_provider);

    private readonly voicesByProvider = signal<Partial<Record<ListedVoiceProvider, RealtimeVoice[]>>>({});

    protected readonly voiceItems = computed<Record<ListedVoiceProvider, SelectItem<string>[]>>(() => ({
        openai: this.itemsOf('openai'),
        gemini: this.itemsOf('gemini'),
    }));

    /** The voice each listed provider's picker shows: the user's, else the provider's app default. */
    protected readonly shownVoices = computed<Record<ListedVoiceProvider, string>>(() => {
        const stored = this.ownVoices();
        return {
            openai: stored.openai ?? DEFAULT_VOICE_BY_PROVIDER.openai,
            gemini: stored.gemini ?? DEFAULT_VOICE_BY_PROVIDER.gemini,
        };
    });

    /** Whether anything in the section differs from its default, so "Reset to defaults" has something to do. */
    protected readonly hasOverrides = computed(() => {
        const { provider, voice_by_provider, language, stop_prompt } = this.voice();
        return (
            provider !== null || Object.keys(voice_by_provider).length > 0 || language !== null || stop_prompt !== null
        );
    });

    protected readonly providerOptions: { value: VoiceProvider; label: string }[] = [
        { value: 'openai', label: 'OpenAI' },
        { value: 'elevenlabs', label: 'ElevenLabs' },
        { value: 'gemini', label: 'Gemini' },
    ];
    protected readonly defaultProvider = DEFAULT_VOICE_PROVIDER;
    protected readonly voiceRows = VOICE_ROWS;
    protected readonly stopPrompt = STOP_PROMPT;
    /** "Auto", the app default, comes first: a new voice agent then works the language out itself. */
    protected readonly languageItems: SelectItem<string | null>[] = AVAILABLE_LANGUAGES.map((language) => ({
        name: language.name,
        value: language.id,
    }));
    protected readonly autoLanguageLabel = 'Auto';

    constructor() {
        this.voicesService
            .getVoices()
            .pipe(takeUntilDestroyed())
            .subscribe({
                next: (voices) => this.voicesByProvider.set({ openai: voices.openai, gemini: voices.gemini }),
                error: () => this.toastService.error('Failed to load voices.'),
            });
    }

    /** OpenAI, the app default, is stored as `null`, so the section keeps following the app default. */
    protected saveProvider(value: unknown): void {
        const option = this.providerOptions.find((candidate) => candidate.value === value);
        if (!option) return;
        const provider = option.value === DEFAULT_VOICE_PROVIDER ? null : option.value;
        if (provider !== this.voice().provider) this.preferencesService.patchSection('voice', { provider });
    }

    /** A listed provider's app default voice, picked, is stored as no voice of its own. */
    protected pickVoice(provider: ListedVoiceProvider, value: unknown): void {
        if (typeof value !== 'string') return;
        this.saveVoice(provider, value === DEFAULT_VOICE_BY_PROVIDER[provider] ? null : value);
    }

    protected resetVoice(provider: ListedVoiceProvider, picker: SelectComponent): void {
        this.saveVoice(provider, null);
        // The reset button is disabled now; without this the focus would drop to the top of the page.
        picker.triggerBtn.nativeElement.focus();
    }

    /**
     * Sends every voice the user keeps, as the server replaces them all at once. `null` leaves `provider` out, so it
     * takes the app default again.
     */
    protected saveVoice(provider: VoiceProvider, voice: string | null): void {
        const { [provider]: current, ...others } = this.ownVoices();
        if ((current ?? null) === voice) return;
        this.preferencesService.patchSection('voice', {
            voice_by_provider: voice === null ? others : { ...others, [provider]: voice },
        });
    }

    protected saveLanguage(value: unknown): void {
        const language = typeof value === 'string' ? value : null;
        if (language !== this.voice().language) this.preferencesService.patchSection('voice', { language });
    }

    protected saveStopPrompt(stopPrompt: string | null): void {
        this.preferencesService.patchSection('voice', { stop_prompt: stopPrompt });
    }

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            "An agent's voice settings start with the app defaults again when voice is turned on for it."
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    private resetToDefaults(): void {
        this.preferencesService.patchSection('voice', {
            provider: null,
            voice_by_provider: {},
            language: null,
            stop_prompt: null,
        });
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page. Named, as the picker
        // shows the provider the reset picks only on the next render.
        this.providerPicker().focus(DEFAULT_VOICE_PROVIDER);
    }

    private itemsOf(provider: ListedVoiceProvider): SelectItem<string>[] {
        return (this.voicesByProvider()[provider] ?? []).map((voice) => ({
            name: voice.name,
            value: voice.id,
            tip: voice.description,
        }));
    }
}
