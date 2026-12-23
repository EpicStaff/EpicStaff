import { SelectItem } from '@shared/components';
import { RealtimeVoice, RealtimeVoicesMap } from '@shared/services';

import { RealtimeAgentDefinition } from '../models/realtime-agent-definition.model';

export type RealtimeProvider = 'openai' | 'elevenlabs' | 'gemini';

/** The voice providers, in the order the pickers show them. */
export const REALTIME_PROVIDERS: SelectItem<RealtimeProvider>[] = [
    { value: 'openai', name: 'OpenAI' },
    { value: 'elevenlabs', name: 'ElevenLabs' },
    { value: 'gemini', name: 'Gemini' },
];

/** The provider config fields of a realtime agent definition (or of a form or dialog data holding them). */
export type RealtimeProviderConfigs = Pick<
    RealtimeAgentDefinition,
    'openai_config' | 'elevenlabs_config' | 'gemini_config'
>;

/** The provider a definition uses and the id of its config. Config ids are per provider. */
export interface ActiveRealtimeConfig {
    provider: RealtimeProvider;
    configId: number;
}

/**
 * The provider whose config is set, with that config's id; null when none is. The server allows at most one,
 * and this order is the one its `provider_name` uses.
 */
export function activeRealtimeConfig(configs: RealtimeProviderConfigs): ActiveRealtimeConfig | null {
    if (configs.openai_config != null) return { provider: 'openai', configId: configs.openai_config };
    if (configs.elevenlabs_config != null) return { provider: 'elevenlabs', configId: configs.elevenlabs_config };
    if (configs.gemini_config != null) return { provider: 'gemini', configId: configs.gemini_config };
    return null;
}

/** The provider whose config is set; null when none is. */
export function activeRealtimeProvider(configs: RealtimeProviderConfigs): RealtimeProvider | null {
    return activeRealtimeConfig(configs)?.provider ?? null;
}

/** The provider's voices from the server catalog; ElevenLabs has none (it takes free-form voice ids). */
export function catalogVoices(
    provider: RealtimeProvider | null,
    voicesMap: Partial<RealtimeVoicesMap> | null
): RealtimeVoice[] {
    if (!provider || provider === 'elevenlabs') return [];
    return voicesMap?.[provider] ?? [];
}

/** The voice that is current, and the provider and voice the definition was saved with. */
export interface VoiceSwitchContext {
    currentVoice: string;
    storedProvider: RealtimeProvider;
    storedVoice: string;
    voicesMap: Partial<RealtimeVoicesMap> | null;
}

/**
 * The voice to use after switching to `provider`. Back on the provider the definition was saved with, its stored
 * voice returns. Otherwise a voice id belongs to one provider: it is kept only if the new provider's catalog
 * offers it, else the provider's default (""). ElevenLabs has no catalog, so its free-form id always starts empty.
 */
export function voiceAfterProviderSwitch(provider: RealtimeProvider, context: VoiceSwitchContext): string {
    if (provider === context.storedProvider) return context.storedVoice;
    const offered = catalogVoices(provider, context.voicesMap).some(
        (candidate) => candidate.id === context.currentVoice
    );
    return offered ? context.currentVoice : '';
}

/**
 * Why a voice cannot be saved: the provider's catalog does not offer it (e.g. a Gemini agent still holding an
 * OpenAI voice), and the server would reject it. Null when there is nothing to report: no voice ("" is the
 * provider's default), or no catalog to check against — still loading, failed to load, or ElevenLabs.
 */
export function unofferedVoiceError(
    provider: RealtimeProvider | null,
    voice: string | null | undefined,
    voicesMap: Partial<RealtimeVoicesMap> | null
): string | null {
    if (!provider || provider === 'elevenlabs' || !voice) return null;
    const catalog = voicesMap?.[provider];
    if (!catalog || catalog.some((candidate) => candidate.id === voice)) return null;
    const providerName = REALTIME_PROVIDERS.find((item) => item.value === provider)?.name ?? provider;
    return `${providerName} does not offer the voice "${voice}". Choose another voice or Default.`;
}
