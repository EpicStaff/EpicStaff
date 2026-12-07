import { describe, expect, it } from 'vitest';

import { buildPreviewImportResult } from './import-preview.util';

describe('buildPreviewImportResult', () => {
    it('reads LLM config settings from both version 6 (under parameters) and version 5 (flat) files', () => {
        const preview = buildPreviewImportResult({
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
        });

        const [current, legacy] = preview['LLMConfig']!.created.items;
        expect(current).toMatchObject({ name: 'Writer', temperature: 0.2, max_tokens: 2048, timeout: 60 });
        expect(legacy).toMatchObject({ name: 'Legacy', temperature: 0.7, max_tokens: 1024, timeout: 30 });
    });

    it('shows no temperature for a config whose model has none', () => {
        const preview = buildPreviewImportResult({
            LLMConfig: [{ id: 1, custom_name: 'Reasoner', parameters: { max_tokens: 2048 } }],
        });

        expect(preview['LLMConfig']!.created.items[0]).not.toHaveProperty('temperature');
    });
});
