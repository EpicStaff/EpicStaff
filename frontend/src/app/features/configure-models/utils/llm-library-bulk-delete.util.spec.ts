import { BulkDeleteTarget } from '@shared/models';
import { describe, expect, it } from 'vitest';

import {
    llmLibraryBulkDeleteGroups,
    LlmLibraryBulkDeleteSource,
    LlmLibrarySelectionKind,
} from './llm-library-bulk-delete.util';

function noopTarget(): BulkDeleteTarget {
    return {
        previewBulkDelete: () => {
            throw new Error('not used in this spec');
        },
        bulkDelete: () => {
            throw new Error('not used in this spec');
        },
        removeFromCache: () => {},
    };
}

function buildSources(): Record<LlmLibrarySelectionKind, LlmLibraryBulkDeleteSource> {
    return {
        llm: {
            label: { singular: 'LLM config', plural: 'LLM configs' },
            target: noopTarget(),
            configs: [
                { id: 1, custom_name: 'GPT-4 config' },
                { id: 2, custom_name: 'GPT-3.5 config' },
            ],
        },
        embedding: {
            label: { singular: 'embedding config', plural: 'embedding configs' },
            target: noopTarget(),
            configs: [{ id: 10, custom_name: 'Ada embedding' }],
        },
        openai: {
            label: { singular: 'OpenAI voice config', plural: 'OpenAI voice configs' },
            target: noopTarget(),
            configs: [{ id: 20, custom_name: 'OpenAI voice A' }],
        },
        elevenlabs: {
            label: { singular: 'ElevenLabs voice config', plural: 'ElevenLabs voice configs' },
            target: noopTarget(),
            configs: [{ id: 30, custom_name: 'ElevenLabs voice A' }],
        },
        gemini: {
            label: { singular: 'Gemini voice config', plural: 'Gemini voice configs' },
            target: noopTarget(),
            configs: [{ id: 40, custom_name: 'Gemini voice A' }],
        },
        decision: {
            label: { singular: 'decision model config', plural: 'decision model configs' },
            target: noopTarget(),
            configs: [{ id: 50, custom_name: 'Jev prod' }],
        },
    };
}

describe('llmLibraryBulkDeleteGroups', () => {
    it('groups the selected ids by kind, named from storage, dropping ids and kinds no longer stored', () => {
        const sources = buildSources();

        const groups = llmLibraryBulkDeleteGroups(
            new Set(['llm:1', 'gemini:40', 'llm:2', 'llm:999', 'embedding:999']),
            sources,
            30
        );
        // A binned config keeps its links, so the dialog says what happens where it is used.
        const recycleBin = { retentionDays: 30, keepsLinks: true };

        expect(groups).toEqual([
            {
                target: sources.llm.target,
                label: { singular: 'LLM config', plural: 'LLM configs' },
                items: [
                    { id: 1, name: 'GPT-4 config' },
                    { id: 2, name: 'GPT-3.5 config' },
                ],
                recycleBin,
            },
            {
                target: sources.gemini.target,
                label: { singular: 'Gemini voice config', plural: 'Gemini voice configs' },
                items: [{ id: 40, name: 'Gemini voice A' }],
                recycleBin,
            },
        ]);
    });
});
