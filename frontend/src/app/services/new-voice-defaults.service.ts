import { computed, inject, Injectable, Signal } from '@angular/core';
import { VoiceProvider } from '@shared/models';

import { UserPreferencesService } from './auth/user-preferences.service';

/** The language and stop word new voice settings are created with; one the user set no default for is left out. */
export interface NewVoiceSpeechSettings {
    language?: string;
    stop_prompt?: string;
}

/** What an agent's new voice (realtime) settings start with, from the user's preferences. */
@Injectable({
    providedIn: 'root',
})
export class NewVoiceDefaultsService {
    private readonly preferencesService = inject(UserPreferencesService);

    private readonly voice = this.preferencesService.section('voice');

    /** The user's provider; `null` leaves the choice to the app. */
    readonly provider: Signal<VoiceProvider | null> = computed(() => this.voice().provider);

    readonly speechSettings: Signal<NewVoiceSpeechSettings> = computed(() => {
        const { language, stop_prompt } = this.voice();
        const settings: NewVoiceSpeechSettings = {};
        if (language !== null) settings.language = language;
        if (stop_prompt !== null) settings.stop_prompt = stop_prompt;
        return settings;
    });

    /** The user's voice for `provider`; `null` leaves it to the app. */
    voiceFor(provider: VoiceProvider): string | null {
        return this.voice().voice_by_provider[provider] ?? null;
    }
}
