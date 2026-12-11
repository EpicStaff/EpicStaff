import { RealtimeVoice } from '@shared/services';

/**
 * Why a stored voice cannot be saved: the provider's voice catalog does not offer it, and the server would reject it.
 * Null when there is nothing to report: no voice ("" is the provider's default), or no catalog to check against —
 * still loading, failed to load, or a provider without one (ElevenLabs takes free-form voice ids).
 */
export function unofferedVoiceError(
    voice: string | null | undefined,
    providerName: string,
    catalog: readonly RealtimeVoice[] | null | undefined
): string | null {
    if (!voice || !catalog) return null;
    if (catalog.some((candidate) => candidate.id === voice)) return null;
    return `${providerName} does not offer the voice "${voice}". Choose another voice or Default.`;
}
