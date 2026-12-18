import { SelectItem } from '@shared/components';

import { LibrarySectionKey } from '../models/llm-library.model';

/** The decision models' name, as their section heading and the Capabilities filter show it. */
export const DECISION_MODELS_LABEL = 'Decision models';

/** The config sections of the AI Models page in their order, with their headings. */
export const AI_MODELS_SECTION_TITLES: Readonly<Record<LibrarySectionKey, string>> = {
    llm: 'LLM',
    embedding: 'Embeddings',
    voice: 'Voice',
    decision: DECISION_MODELS_LABEL,
};

/** The AI Models page's Capabilities filter: all sections (null), or one of them, by section key. */
export const LLM_LIBRARY_CAPABILITIES: SelectItem[] = [
    { name: 'All capabilities', value: null },
    { name: AI_MODELS_SECTION_TITLES.llm, value: 'llm' },
    { name: AI_MODELS_SECTION_TITLES.embedding, value: 'embedding' },
    { name: AI_MODELS_SECTION_TITLES.voice, value: 'voice' },
    { name: DECISION_MODELS_LABEL, value: 'decision' },
];

/** What "Create model" offers: a config of one section's kind, by section key. */
export const AI_MODELS_ADD_OPTIONS: readonly { key: LibrarySectionKey; label: string }[] = [
    { key: 'llm', label: AI_MODELS_SECTION_TITLES.llm },
    { key: 'embedding', label: 'Embedding' },
    { key: 'voice', label: AI_MODELS_SECTION_TITLES.voice },
    { key: 'decision', label: 'Decision model' },
];
