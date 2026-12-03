import { TestBed } from '@angular/core/testing';

import {
    KnowledgeCollectionWithoutSearchConfigWarning,
    KnowledgeRagOutdatedWarning,
    SessionWarningItem,
} from '../../models/warning-messages.model';
import { WarningMessagesComponent } from './warning-messages.component';

const UNREADABLE_WARNING_TEXT = 'A warning was reported without a description.';

const COLLECTION_WITHOUT_SEARCH_CONFIG: KnowledgeCollectionWithoutSearchConfigWarning = {
    type: 'knowledge_collection_without_search_config',
    node_id: 12,
    node_name: 'Researcher',
    node_type: 'agent',
    collection_id: 4,
    collection_name: 'Handbook',
    reason: "Knowledge collection 'Handbook', used by 'Researcher', has no search configuration.",
};

const RAG_OUTDATED: KnowledgeRagOutdatedWarning = {
    type: 'knowledge_rag_outdated',
    node_id: 13,
    node_name: 'Lookup',
    node_type: 'knowledge',
    flow_id: 3,
    flow_name: null,
    collection_id: 4,
    collection_name: 'Handbook',
    rag_type: 'naive',
    rag_id: 21,
    outdated_reasons: { documents_changed: 'Documents changed since indexing.' },
    reason: "The naive RAG of knowledge collection 'Handbook', used by 'Lookup', is outdated.",
};

function render(messages: unknown): HTMLElement {
    const fixture = TestBed.createComponent(WarningMessagesComponent);
    fixture.componentRef.setInput('messages', messages as SessionWarningItem[] | null);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function shownWarnings(element: HTMLElement): string[] {
    return Array.from(element.querySelectorAll('.warning-text')).map((node) => node.textContent?.trim() ?? '');
}

describe('WarningMessagesComponent', () => {
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it.each<[string, unknown, string[]]>([
        [
            'a plain string as is',
            ['Persistent variable "x" was not found.'],
            ['Persistent variable "x" was not found.'],
        ],
        [
            'the reason of a collection without search configuration',
            [COLLECTION_WITHOUT_SEARCH_CONFIG],
            [COLLECTION_WITHOUT_SEARCH_CONFIG.reason],
        ],
        ['the reason of an outdated RAG', [RAG_OUTDATED], [RAG_OUTDATED.reason]],
        [
            'the reason of a warning type it does not know',
            [{ type: 'future_warning', reason: 'Something new.' }],
            ['Something new.'],
        ],
        [
            'generic text for an object without a reason',
            [{ type: 'future_warning', node_id: 1 }],
            [UNREADABLE_WARNING_TEXT],
        ],
        [
            'generic text for an object with a blank reason',
            [{ type: 'future_warning', reason: '  ' }],
            [UNREADABLE_WARNING_TEXT],
        ],
        [
            'generic text for an item that is neither text nor object',
            [42, null],
            [UNREADABLE_WARNING_TEXT, UNREADABLE_WARNING_TEXT],
        ],
        ['strings and objects mixed, in order', ['Old warning.', RAG_OUTDATED], ['Old warning.', RAG_OUTDATED.reason]],
    ])('shows %s', (_case, messages, expected) => {
        const element = render(messages);

        expect(shownWarnings(element)).toEqual(expected);
        expect(element.querySelector('.warning-count')?.textContent?.trim()).toBe(`(${expected.length})`);
    });

    it.each<[string, unknown]>([
        ['null', null],
        ['an empty list', []],
    ])('shows no warnings block for %s', (_case, messages) => {
        const element = render(messages);

        expect(element.querySelector('.warning-container')).toBeNull();
    });

    it('shows every copy of a repeated warning without a duplicate-key complaint', () => {
        const consoleWarn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);

        const element = render(['Same text.', 'Same text.', RAG_OUTDATED, RAG_OUTDATED]);

        expect(shownWarnings(element)).toEqual(['Same text.', 'Same text.', RAG_OUTDATED.reason, RAG_OUTDATED.reason]);
        expect(consoleWarn).not.toHaveBeenCalled();
    });
});
