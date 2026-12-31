import { DIALOG_DATA } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';

import { ImportResult, SkippedImportEntry } from '../../../../core/models/import-result.model';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { ImportResultDialogComponent } from './import-result-dialog.component';

/** jsdom has no ResizeObserver; the dialog watches its summary strip with one. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

const VOICE_CONFIG_LEFT_OUT: SkippedImportEntry = {
    entity_type: 'OpenAIRealtimeConfig',
    entity_id: 4,
    name: 'Voice assistant',
    reason: 'disabled',
};

function render(importResult: ImportResult, secretActions: ActionCode[] = []): HTMLElement {
    TestBed.configureTestingModule({
        imports: [ImportResultDialogComponent],
        providers: [
            provideRouter([]),
            provideHttpClient(),
            provideHttpClientTesting(),
            provideFakeDialogRef(),
            { provide: DIALOG_DATA, useValue: { importResult } },
        ],
    });
    TestBed.inject(PermissionsService).setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: null,
        permissions: { [ResourceCode.Secrets]: secretActions } as ActivePermissions['permissions'],
    });
    const fixture = TestBed.createComponent(ImportResultDialogComponent);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function text(host: HTMLElement, selector: string): string | undefined {
    return host.querySelector(selector)?.textContent?.trim();
}

const ELEVENLABS_CONFIG_LEFT_OUT: SkippedImportEntry = {
    entity_type: 'ElevenLabsRealtimeConfig',
    entity_id: 9,
    name: 'Phone line',
    reason: 'disabled',
};

/** An import result carrying only the server's report on the secrets the import's code names. */
const NOTHING_ABOUT_SECRETS: ImportResult = {};

const SECRET_LEFT_UNBOUND = {
    entity_type: 'PythonNode',
    name: 'Fetch',
    field: 'python_code',
    secret_name: 'SLACK_TOKEN',
    reason: 'not_found' as const,
};

const SECRETS_LEFT_UNBOUND: ImportResult = { missing_secrets: [SECRET_LEFT_UNBOUND] };

/** The import created OPENAI_KEY with a placeholder value and bound the existing GITHUB_TOKEN and JIRA_TOKEN. */
const SECRETS_CREATED_AND_REUSED: ImportResult = {
    Secret: {
        total: 3,
        created: { count: 1, items: [{ id: 11, name: 'OPENAI_KEY' }] },
        reused: {
            count: 2,
            items: [
                { id: 5, name: 'GITHUB_TOKEN' },
                { id: 6, name: 'JIRA_TOKEN' },
            ],
        },
    },
};

function importedFlowsAndTools(): ImportResult {
    return {
        Flow: {
            total: 2,
            created: { count: 1, items: [{ id: 1, name: 'Billing' }] },
            reused: { count: 1, items: [{ id: 2, name: 'Support' }] },
        },
        PythonCodeTool: {
            total: 3,
            created: {
                count: 3,
                items: [
                    { id: 3, name: 'Writer' },
                    { id: 4, name: 'Editor' },
                    { id: 5, name: 'Reviewer' },
                ],
            },
            reused: { count: 0, items: [] },
        },
    };
}

function normalizedText(element: Element | null): string {
    return (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function legacyEntry(entityType: string, entityId: number): SkippedImportEntry {
    return { entity_type: entityType, entity_id: entityId, name: null, reason: 'unsupported' };
}

describe('ImportResultDialogComponent', () => {
    it.each([
        { skippedEntries: 'none', skipped: undefined, skippedCounts: null, secrets: NOTHING_ABOUT_SECRETS },
        { skippedEntries: 'an empty list', skipped: [], skippedCounts: null, secrets: NOTHING_ABOUT_SECRETS },
        // A name left unbound is no entity: it changes no count.
        {
            skippedEntries: 'none, but secret names left unbound,',
            skipped: undefined,
            skippedCounts: null,
            secrets: SECRETS_LEFT_UNBOUND,
        },
        {
            skippedEntries: 'a voice config',
            skipped: [VOICE_CONFIG_LEFT_OUT],
            skippedCounts: ['1 OpenAI Realtime Model Configuration'],
            secrets: NOTHING_ABOUT_SECRETS,
        },
        {
            skippedEntries: 'voice configs of two types',
            skipped: [
                ELEVENLABS_CONFIG_LEFT_OUT,
                VOICE_CONFIG_LEFT_OUT,
                { ...ELEVENLABS_CONFIG_LEFT_OUT, entity_id: 10, name: 'Front desk' },
            ],
            skippedCounts: ['2 ElevenLabs Realtime Model Configuration', '1 OpenAI Realtime Model Configuration'],
            secrets: NOTHING_ABOUT_SECRETS,
        },
    ])(
        'counts and lists only the imported entities when the server reports $skippedEntries skipped',
        ({ skipped, skippedCounts, secrets }) => {
            const host = render({ ...importedFlowsAndTools(), skipped, ...secrets });

            expect(text(host, '.summary-title .summary-count')).toBe('5');
            expect(text(host, '.created-count')).toBe('4');
            expect(text(host, '.reused-count')).toBe('1');
            expect(host.querySelectorAll('.summary-list .summary-item')).toHaveLength(2);
            expect(host.querySelectorAll('.entity-group')).toHaveLength(2);
            // What was left out is counted per entity type, in the order the file lists them.
            const skippedNote = text(host, '[data-test="import-result-skipped"]');
            if (skippedCounts === null) {
                expect(skippedNote).toBeUndefined();
            } else {
                const positions = skippedCounts.map((count) => skippedNote!.indexOf(count));
                expect(positions.every((position) => position >= 0)).toBe(true);
                expect(positions).toEqual([...positions].sort((left, right) => left - right));
            }
        }
    );

    /** The card in the Import Summary row whose label is `label`. */
    function summaryCard(host: HTMLElement, label: string): Element | undefined {
        return Array.from(host.querySelectorAll('.summary-list .summary-item')).find(
            (card) => normalizedText(card.querySelector('.summary-label')).replace(/^\d+\s*/, '') === label
        );
    }

    /** The items listed under the entity group titled `label`, each with its created or reused badge. */
    function groupItems(host: HTMLElement, label: string): { name: string; status: string }[] {
        const group = Array.from(host.querySelectorAll('.entity-group')).find((candidate) =>
            normalizedText(candidate.querySelector('.entity-type-title')).startsWith(label)
        );
        return Array.from(group?.querySelectorAll('.entity-item') ?? []).map((item) => ({
            name: normalizedText(item.querySelector('.item-name')),
            status: normalizedText(item.querySelector('.item-status')),
        }));
    }

    it('shows the secrets as a card counted in the totals, listing the created and the reused ones', () => {
        const host = render({ ...importedFlowsAndTools(), ...SECRETS_CREATED_AND_REUSED });

        expect(text(host, '.summary-title .summary-count')).toBe('8');
        expect(text(host, '.created-count')).toBe('5');
        expect(text(host, '.reused-count')).toBe('3');
        const card = summaryCard(host, 'Secret');
        expect(card).toBeDefined();
        expect(normalizedText(card!.querySelector('.summary-count'))).toBe('3');
        expect(groupItems(host, 'Secret')).toEqual([
            { name: 'OPENAI_KEY', status: 'Created' },
            { name: 'GITHUB_TOKEN', status: 'Reused' },
            { name: 'JIRA_TOKEN', status: 'Reused' },
        ]);
    });

    /** The "Open in Secrets" links shown, each with the text of the list row it stands in. */
    function secretLinks(host: HTMLElement): { row: string; href: string | null; target: string | null }[] {
        return Array.from(host.querySelectorAll('a'))
            .filter((link) => (link.getAttribute('aria-label') ?? normalizedText(link)) === 'Open in Secrets')
            .map((link) => {
                let row: Element = link;
                while (normalizedText(row).replace('Open in Secrets', '').trim() === '') row = row.parentElement!;
                return {
                    row: normalizedText(row),
                    href: link.getAttribute('href'),
                    target: link.getAttribute('target'),
                };
            });
    }

    it.each([
        {
            role: 'who can read and update secrets',
            secretActions: [ActionCode.Read, ActionCode.Update],
            links: [
                {
                    row: expect.stringContaining('OPENAI_KEY'),
                    href: '/settings/secrets?search=OPENAI_KEY',
                    target: '_blank',
                },
                {
                    row: expect.stringContaining('my key&x'),
                    href: '/settings/secrets?search=my%20key%26x',
                    target: '_blank',
                },
            ],
        },
        { role: 'who can only read secrets', secretActions: [ActionCode.Read, ActionCode.Use], links: [] },
        { role: 'who can only update secrets', secretActions: [ActionCode.Update], links: [] },
    ])(
        'links each created secret, and nothing else, to its row in Secrets for a user $role',
        ({ secretActions, links }) => {
            const secrets: ImportResult = {
                Secret: {
                    total: 3,
                    created: {
                        count: 2,
                        items: [
                            { id: 11, name: 'OPENAI_KEY' },
                            { id: 12, name: 'my key&x' },
                        ],
                    },
                    reused: { count: 1, items: [{ id: 5, name: 'GITHUB_TOKEN' }] },
                },
            };

            const host = render({ ...importedFlowsAndTools(), ...secrets }, secretActions);

            expect(secretLinks(host)).toEqual(links);
        }
    );

    it.each([
        {
            report: 'secrets created and reused, and names left unbound',
            secrets: { ...SECRETS_CREATED_AND_REUSED, ...SECRETS_LEFT_UNBOUND },
        },
        { report: 'names left unbound', secrets: SECRETS_LEFT_UNBOUND },
    ])('shows no name left unbound anywhere when the server reports $report: the toast tells them', ({ secrets }) => {
        const host = render({ ...importedFlowsAndTools(), ...secrets });

        expect(host.textContent).not.toContain('SLACK_TOKEN');
    });

    it.each([
        {
            skippedEntries: 'none',
            skipped: [],
            disabledLine: undefined,
            unsupportedLine: undefined,
        },
        {
            skippedEntries: 'legacy entries only',
            skipped: [legacyEntry('Agent', 1), legacyEntry('Project', 2), legacyEntry('Agent', 3)],
            disabledLine: undefined,
            unsupportedLine: 'Not imported (no longer supported): 2 Agent (legacy), 1 Project (legacy)',
        },
        {
            skippedEntries: 'legacy entries and a voice config',
            skipped: [VOICE_CONFIG_LEFT_OUT, legacyEntry('CrewNode', 5), legacyEntry('CrewTag', 6)],
            disabledLine: 'Not imported (voice is off on this server): 1 OpenAI Realtime Model Configuration',
            unsupportedLine: 'Not imported (no longer supported): 1 Crew Node (legacy), 1 Project Tag (legacy)',
        },
    ])(
        'groups what the server left out by reason when it reports $skippedEntries',
        ({ skipped, disabledLine, unsupportedLine }) => {
            const host = render({ skipped });

            expect(text(host, '[data-test="import-result-skipped"]')).toBe(disabledLine);
            expect(text(host, '[data-test="import-result-unsupported"]')).toBe(unsupportedLine);
        }
    );

    it.each([
        { reported: 'no warnings', warnings: undefined, shown: [] },
        { reported: 'an empty list', warnings: [], shown: [] },
        {
            reported: 'two warnings',
            warnings: ['Approvers of "Sign-off" were removed.', 'Approvers of "Legal" were removed.'],
            shown: ['Approvers of "Sign-off" were removed.', 'Approvers of "Legal" were removed.'],
        },
    ])('shows each warning the server reports as its own note when it reports $reported', ({ warnings, shown }) => {
        const host = render({ warnings });

        const notes = Array.from(host.querySelectorAll('app-warning-note'), (note) => note.textContent?.trim());
        expect(notes).toEqual(shown);
    });
});
