import { VoiceProvider } from '@shared/models';

export interface Voice {
    id: string;
    name: string;
}

export const AVAILABLE_VOICES: Voice[] = [
    { id: 'alloy', name: 'Alloy' },
    { id: 'ash', name: 'Ash' },
    { id: 'ballad', name: 'Ballad' },
    { id: 'coral', name: 'Coral' },
    { id: 'echo', name: 'Echo' },

    { id: 'sage', name: 'Sage' },
    { id: 'shimmer', name: 'Shimmer' },
    { id: 'verse', name: 'Verse' },
];

/** The provider an agent's voice settings start with while the user has not picked one. */
export const DEFAULT_VOICE_PROVIDER: VoiceProvider = 'openai';

/** The voice an agent's voice settings start with, as the server's default; it is an OpenAI voice. */
export const DEFAULT_REALTIME_VOICE = 'alloy';

/**
 * The voice each provider speaks with while none is set: OpenAI the server's default, Gemini the one the realtime
 * service falls back to. ElevenLabs has none: its voice is an ID the user types.
 */
export const DEFAULT_VOICE_BY_PROVIDER: Readonly<Record<VoiceProvider, string>> = {
    openai: DEFAULT_REALTIME_VOICE,
    elevenlabs: '',
    gemini: 'Puck',
};

/** The stop word an agent's voice settings start with, as the server's default. */
export const DEFAULT_REALTIME_STOP_PROMPT = 'stop';
