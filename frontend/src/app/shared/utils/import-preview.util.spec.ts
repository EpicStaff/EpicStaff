import { describe, expect, it } from 'vitest';

import { SkippedImportEntry } from '../../core/models/import-result.model';
import { buildPreviewImportResult, enrichImportResult } from './import-preview.util';

describe('buildPreviewImportResult', () => {
    const VOICE_ON = { isRealtimeEnabled: true };

    it('reads LLM config settings from both version 6 (under parameters) and version 5 (flat) files', () => {
        const preview = buildPreviewImportResult(
            {
                LLMConfig: [
                    {
                        id: 1,
                        custom_name: 'Writer',
                        timeout: 60,
                        parameters: { temperature: 0.2, max_tokens: 2048 },
                        connection: {},
                    },
                    { id: 2, custom_name: 'Legacy', timeout: 30, temperature: 0.7, max_tokens: 1024 },
                ],
            },
            VOICE_ON
        );

        const [current, legacy] = preview['LLMConfig']!.created.items;
        expect(current).toMatchObject({ name: 'Writer', temperature: 0.2, max_tokens: 2048, timeout: 60 });
        expect(legacy).toMatchObject({ name: 'Legacy', temperature: 0.7, max_tokens: 1024, timeout: 30 });
    });

    it('shows no temperature for a config whose model has none', () => {
        const preview = buildPreviewImportResult(
            { LLMConfig: [{ id: 1, custom_name: 'Reasoner', parameters: { max_tokens: 2048 } }] },
            VOICE_ON
        );

        expect(preview['LLMConfig']!.created.items[0]).not.toHaveProperty('temperature');
    });

    it.each([
        { voice: 'off', isRealtimeEnabled: false, listed: ['AgentDefinition', 'LLMConfig'] },
        {
            voice: 'on',
            isRealtimeEnabled: true,
            listed: [
                'AgentDefinition',
                'ElevenLabsRealtimeConfig',
                'GeminiRealtimeConfig',
                'LLMConfig',
                'OpenAIRealtimeConfig',
            ],
        },
    ])(
        'lists the voice configs of the file only with voice $voice, and never the legacy CrewAI entities',
        ({ isRealtimeEnabled, listed }) => {
            const preview = buildPreviewImportResult(
                {
                    AgentDefinition: [{ id: 1, name: 'Writer' }],
                    Agent: [{ id: 10, role: 'Legacy writer' }],
                    Project: [{ id: 11, name: 'Legacy crew' }],
                    AgentTag: [{ id: 12, name: 'Legacy agent tag' }],
                    CrewTag: [{ id: 13, name: 'Legacy crew tag' }],
                    LLMConfig: [{ id: 2, custom_name: 'GPT writer' }],
                    OpenAIRealtimeConfig: [{ id: 3, custom_name: 'OpenAI voice' }],
                    ElevenLabsRealtimeConfig: [{ id: 4, custom_name: 'ElevenLabs voice' }],
                    GeminiRealtimeConfig: [{ id: 5, custom_name: 'Gemini voice' }],
                },
                { isRealtimeEnabled }
            );

            expect(Object.keys(preview).sort()).toEqual(listed);
        }
    );
});

describe('enrichImportResult', () => {
    const VOICE_CONFIG_LEFT_OUT: SkippedImportEntry = {
        entity_type: 'OpenAIRealtimeConfig',
        entity_id: 4,
        name: 'Voice assistant',
        reason: 'disabled',
    };

    it.each([
        { skippedEntries: 'none', skipped: [] },
        { skippedEntries: 'a voice config', skipped: [VOICE_CONFIG_LEFT_OUT] },
    ])(
        'keeps the skipped list ($skippedEntries) as the server sent it, next to the enriched entities',
        ({ skipped }) => {
            const enriched = enrichImportResult(
                {
                    Flow: {
                        total: 1,
                        created: { count: 1, items: [{ id: 9, name: 'Billing' }] },
                        reused: { count: 0, items: [] },
                    },
                    skipped,
                },
                { Flow: [{ id: 9, name: 'Billing', description: 'Bills customers' }] }
            );

            expect(enriched.skipped).toEqual(skipped);
            expect(enriched.Flow!.created.items).toEqual([{ id: 9, name: 'Billing', description: 'Bills customers' }]);
        }
    );
});
