import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { UnsavedChangesDialogService, UnsavedChangesResult } from '@shared/components';
import { of, Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { ModelPolicyProvider, ModelPolicyTier, OrganizationModelPolicy } from '../../models/model-policy.model';
import { AllowedModelsEditorComponent, AllowedModelsEditorData } from './allowed-models-editor.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const POLICY_URL = '/api/admin/organizations/7/model-policy/';
const SEARCH_SETTLE_MS = 200;

const LLM_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['gpt-large', 'gpt-small'] },
    { provider: 'anthropic', label: 'Anthropic', models: ['claude-large', 'claude-small'] },
];
const EMBEDDING_PROVIDERS: ModelPolicyProvider[] = [{ provider: 'openai', label: 'OpenAI', models: ['embed-large'] }];
// "wide-" matches the 200 Bulk models; "wide" also matches Spare's one: 201 across two groups.
const WIDE_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'bulk', label: 'Bulk', models: Array.from({ length: 200 }, (_, index) => `wide-${index}`) },
    { provider: 'spare', label: 'Spare', models: ['wider'] },
];

// One model of each LLM provider is granted and enabled; every embedding model is granted and enabled.
const POLICY: OrganizationModelPolicy = {
    granted_llm_models: [
        { provider: 'openai', model: 'gpt-large' },
        { provider: 'anthropic', model: 'claude-large' },
    ],
    granted_embedding_models: null,
    enabled_llm_models: [
        { provider: 'openai', model: 'gpt-large' },
        { provider: 'anthropic', model: 'claude-large' },
    ],
    enabled_embedding_models: null,
    custom_models_allowed: true,
    catalog_counts: { llm: 4, embedding: 1 },
    updated_at: null,
    updated_by: null,
};

describe('AllowedModelsEditorComponent', () => {
    let fixture: ComponentFixture<AllowedModelsEditorComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock; keydownEvents: Subject<KeyboardEvent> };
    let toast: { success: Mock; error: Mock };
    let unsavedChanges: { confirm: Mock };

    /** Creates the editor; its three load requests are left open. */
    function create(tier: ModelPolicyTier): void {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>() };
        toast = { success: vi.fn(), error: vi.fn() };
        unsavedChanges = { confirm: vi.fn() };
        const data: AllowedModelsEditorData = { organizationId: 7, organizationName: 'Acme', tier };
        TestBed.configureTestingModule({
            imports: [AllowedModelsEditorComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
                { provide: ToastService, useValue: toast },
                { provide: UnsavedChangesDialogService, useValue: unsavedChanges },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AllowedModelsEditorComponent);
        element = fixture.nativeElement as HTMLElement;
        // the CDK dialog reports the keys pressed inside it, after they bubbled through the content
        element.addEventListener('keydown', (event) => dialogRef.keydownEvents.next(event));
        settle();
    }

    function render(
        tier: ModelPolicyTier,
        { llm = LLM_PROVIDERS, policy = POLICY }: { llm?: ModelPolicyProvider[]; policy?: OrganizationModelPolicy } = {}
    ): void {
        create(tier);
        http.expectOne(POLICY_URL).flush(policy);
        http.expectOne(`${POLICY_URL}models/?kind=llm&tier=${tier}`).flush(llm);
        http.expectOne(`${POLICY_URL}models/?kind=embedding&tier=${tier}`).flush(EMBEDDING_PROVIDERS);
        settle();
    }

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function group(label: string): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('.group')).find(
            (candidate) => candidate.querySelector('.group__label')?.textContent?.trim() === label
        )!;
    }

    function groupLabels(): string[] {
        return Array.from(element.querySelectorAll('.group__label')).map((label) => label.textContent!.trim());
    }

    function matchCounts(): string[] {
        return Array.from(element.querySelectorAll('.group__matches')).map((count) => count.textContent!.trim());
    }

    function modelNames(): string[] {
        return Array.from(element.querySelectorAll('.model__name')).map((name) => name.textContent!.trim());
    }

    function toggleGroup(label: string): void {
        group(label).querySelector<HTMLButtonElement>('.group__toggle')!.click();
        settle();
    }

    function modelBox(name: string): HTMLInputElement {
        const row = Array.from(element.querySelectorAll<HTMLElement>('.model')).find(
            (candidate) => candidate.querySelector('.model__name')?.textContent?.trim() === name
        )!;
        return row.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    function clickModel(name: string): void {
        modelBox(name).click();
        settle();
    }

    function clickProviderBox(label: string): void {
        group(label).querySelector<HTMLInputElement>('.group__header input[type="checkbox"]')!.click();
        settle();
    }

    function clickHideUnselectedProviders(): void {
        element.querySelector<HTMLInputElement>('.toolbar__selected-only input')!.click();
        settle();
    }

    function clickRestrict(): void {
        element.querySelector<HTMLInputElement>('.restrict app-toggle-switch input')!.click();
        settle();
    }

    function openTab(label: string): void {
        Array.from(element.querySelectorAll<HTMLButtonElement>('app-tab-button button'))
            .find((button) => button.textContent?.includes(label))!
            .click();
        settle();
    }

    function searchInput(): HTMLInputElement {
        return element.querySelector<HTMLInputElement>('app-search input')!;
    }

    /** Types the term; the list follows once the term has settled. */
    function type(term: string): void {
        searchInput().value = term;
        searchInput().dispatchEvent(new Event('input'));
        settle();
    }

    function search(term: string): void {
        type(term);
        vi.advanceTimersByTime(SEARCH_SETTLE_MS);
        settle();
    }

    function warnings(): string[] {
        return Array.from(element.querySelectorAll('app-warning-note')).map((note) => note.textContent!.trim());
    }

    function emptyLines(): string[] {
        return Array.from(element.querySelectorAll('.groups__empty span')).map((line) => line.textContent!.trim());
    }

    function clickButton(label: string): void {
        Array.from(element.querySelectorAll<HTMLButtonElement>('.header app-button button'))
            .find((button) => button.textContent?.trim() === label)!
            .click();
        settle();
    }

    function press(target: Element, key: string): void {
        target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
        settle();
    }

    function expectPatch(): ReturnType<HttpTestingController['expectOne']> {
        return http.expectOne({ method: 'PATCH', url: POLICY_URL });
    }

    it('renders no model rows for a collapsed provider', () => {
        render('granted');

        expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);
        expect(modelNames()).toEqual([]);

        toggleGroup('OpenAI');

        expect(modelNames()).toEqual(['gpt-large', 'gpt-small']);
        expect(group('OpenAI').querySelector('.group__toggle')!.getAttribute('aria-expanded')).toBe('true');
    });

    it('says the models could not be loaded when a load request fails', () => {
        create('granted');

        http.expectOne(POLICY_URL).flush(
            { type: 'server_error', errors: [{ code: 'error', detail: 'Server error', attr: null, context: null }] },
            { status: 500, statusText: 'Error' }
        );
        // the failed load drops the other two requests
        http.match(() => true);
        settle();

        expect(element.textContent).toContain('Allowed models could not be loaded.');
        expect(toast.error).toHaveBeenCalledWith('Server error');
        expect(element.querySelector('.groups')).toBeNull();
    });

    it.each([
        { term: 'SMALL', providers: ['OpenAI', 'Anthropic'], models: ['gpt-small', 'claude-small'] },
        { term: 'anthrop', providers: ['Anthropic'], models: ['claude-large', 'claude-small'] },
        { term: 'nothing-like-it', providers: [], models: [] },
    ])('a search for $term shows the matching providers open with their matching models', (example) => {
        render('granted');

        search(example.term);

        expect(groupLabels()).toEqual(example.providers);
        expect(modelNames()).toEqual(example.models);
    });

    it('filters the list only once the search term has settled', () => {
        render('granted');

        type('anthrop');
        expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);

        vi.advanceTimersByTime(SEARCH_SETTLE_MS);
        settle();
        expect(groupLabels()).toEqual(['Anthropic']);
    });

    it('opens no group for a one-character term and shows each provider its matches', () => {
        render('granted');

        search('g');

        expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);
        expect(modelNames()).toEqual([]);
        expect(matchCounts()).toEqual(['2 matches', '1 match']);
    });

    it.each([
        { term: 'wide-', providers: ['Bulk'], rows: 200, counts: ['200 matches'] },
        { term: 'wide', providers: ['Bulk', 'Spare'], rows: 0, counts: ['200 matches', '1 match'] },
    ])(
        'a search for $term opens the groups only up to 200 matches in all ($rows rows)',
        ({ term, providers, rows, counts }) => {
            render('granted', { llm: WIDE_PROVIDERS });

            search(term);

            expect(groupLabels()).toEqual(providers);
            expect(modelNames().length).toBe(rows);
            expect(matchCounts()).toEqual(counts);
            // the selection count stays next to the matches
            expect(group('Bulk').querySelector('.group__count')!.textContent!.replace(/\s+/g, ' ').trim()).toBe(
                '0 of 200'
            );
        }
    );

    it('a header click during a search closes and reopens a group the search opened', () => {
        render('granted');
        search('small');

        toggleGroup('OpenAI');
        expect(modelNames()).toEqual(['claude-small']);

        toggleGroup('OpenAI');
        expect(modelNames()).toEqual(['gpt-small', 'claude-small']);
    });

    it('a header click during a broad search opens that group', () => {
        render('granted', { llm: WIDE_PROVIDERS });
        search('wide');

        toggleGroup('Spare');

        expect(modelNames()).toEqual(['wider']);
    });

    describe('"Hide providers with no selected models"', () => {
        // OpenAI has one of its two models ticked; Anthropic has none.
        const OPENAI_ONLY: OrganizationModelPolicy = {
            ...POLICY,
            granted_llm_models: [{ provider: 'openai', model: 'gpt-large' }],
            enabled_llm_models: [{ provider: 'openai', model: 'gpt-large' }],
        };

        it('hides a provider with no ticked model and shows every model of one with a tick', () => {
            render('granted', { policy: OPENAI_ONLY });

            clickHideUnselectedProviders();
            toggleGroup('OpenAI');

            expect(groupLabels()).toEqual(['OpenAI']);
            expect(modelNames()).toEqual(['gpt-large', 'gpt-small']);
        });

        it('searches only the providers it keeps, unticked models included', () => {
            render('granted', { policy: OPENAI_ONLY });
            clickHideUnselectedProviders();

            search('small');

            expect(groupLabels()).toEqual(['OpenAI']);
            expect(modelNames()).toEqual(['gpt-small']);
        });

        it('keeps a provider whose last tick is removed in view until the filter is switched on again', () => {
            render('granted');
            clickHideUnselectedProviders();
            toggleGroup('OpenAI');

            clickModel('gpt-large');

            expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);

            clickHideUnselectedProviders();
            clickHideUnselectedProviders();

            expect(groupLabels()).toEqual(['Anthropic']);
        });
    });

    it('warns how many enabled models the granted models being saved would remove', () => {
        render('granted');
        expect(warnings()).toEqual([]);

        // partly ticked → all ticked: nothing enabled is lost
        clickProviderBox('OpenAI');
        expect(warnings()).toEqual([]);

        // all ticked → none: the enabled gpt-large goes
        clickProviderBox('OpenAI');
        expect(warnings()).toEqual(["Saving removes 1 model from this organization's enabled models."]);
    });

    it('warns when a restricted kind has no model ticked, next to the removal warning', () => {
        render('granted');

        clickProviderBox('OpenAI');
        clickProviderBox('OpenAI');
        clickProviderBox('Anthropic');
        clickProviderBox('Anthropic');

        expect(warnings()).toEqual([
            'No LLM models selected: members will not be able to use any LLM model.',
            "Saving removes 2 models from this organization's enabled models.",
        ]);
    });

    it('warns about the enabled embedding models once restricted with none ticked', () => {
        render('enabled');
        openTab('Embedding models');
        expect(warnings()).toEqual([]);

        clickRestrict();

        expect(warnings()).toEqual([
            'No embedding models selected: members will not be able to use any embedding model.',
        ]);
    });

    it('warns on open when the stored enabled list is empty', () => {
        render('enabled', { policy: { ...POLICY, enabled_llm_models: [] } });

        expect(warnings()).toEqual(['No LLM models selected: members will not be able to use any LLM model.']);
    });

    describe('restricting granted models the organization could all use', () => {
        // Every model is granted; the organization enabled two LLM models and its one embedding model.
        const ALL_GRANTED: OrganizationModelPolicy = {
            ...POLICY,
            granted_llm_models: null,
            enabled_llm_models: [
                { provider: 'anthropic', model: 'claude-small' },
                { provider: 'openai', model: 'gpt-large' },
            ],
            granted_embedding_models: null,
            enabled_embedding_models: [{ provider: 'openai', model: 'embed-large' }],
        };

        function notes(): string[] {
            return Array.from(element.querySelectorAll('app-hint-message')).map((note) => note.textContent!.trim());
        }

        function tabCount(label: string): string {
            return Array.from(element.querySelectorAll('app-tab-button'))
                .find((tab) => tab.textContent?.includes(label))!
                .querySelector('.tabs__count')!
                .textContent!.replace(/\s+/g, ' ')
                .trim();
        }

        it('starts from the enabled models and saves them as the granted ones', () => {
            render('granted', { policy: ALL_GRANTED });

            clickRestrict();

            expect(tabCount('LLM models')).toBe('2 of 4');
            expect(notes()).toEqual(['Started from the 2 enabled models. Add or remove models as needed.']);
            expect(warnings()).toEqual([]);
            clickButton('Save');
            const request = expectPatch();
            expect(request.request.body).toEqual({
                granted_llm_models: [
                    { provider: 'openai', model: 'gpt-large' },
                    { provider: 'anthropic', model: 'claude-small' },
                ],
                granted_embedding_models: null,
            });
            request.flush({ ...POLICY, pruned: { llm: 0, embedding: 0 } });
        });

        it('skips enabled models the providers no longer offer', () => {
            render('granted', {
                policy: {
                    ...ALL_GRANTED,
                    enabled_llm_models: [
                        { provider: 'openai', model: 'gpt-retired' },
                        { provider: 'gone', model: 'anything' },
                        { provider: 'anthropic', model: 'claude-small' },
                    ],
                },
            });

            clickRestrict();

            expect(tabCount('LLM models')).toBe('1 of 4');
            expect(notes()).toEqual(['Started from the 1 enabled model. Add or remove models as needed.']);
        });

        it.each([{ enabled: null }, { enabled: [] }])(
            'starts with nothing ticked when the enabled models are $enabled',
            ({ enabled }) => {
                render('granted', { policy: { ...ALL_GRANTED, enabled_llm_models: enabled } });

                clickRestrict();

                expect(tabCount('LLM models')).toBe('0 of 4');
                expect(warnings()).toEqual(['No LLM models selected: members will not be able to use any LLM model.']);
                expect(notes()).toEqual([]);
            }
        );

        it('does not start from the enabled models when the granted models were already restricted', () => {
            render('granted', { policy: { ...ALL_GRANTED, granted_llm_models: [] } });

            clickRestrict();
            clickRestrict();

            expect(tabCount('LLM models')).toBe('0 of 4');
            expect(notes()).toEqual([]);
        });

        it('does not start the enabled models from themselves', () => {
            render('enabled', {
                policy: { ...ALL_GRANTED, enabled_llm_models: [{ provider: 'openai', model: 'gpt-large' }] },
            });
            toggleGroup('OpenAI');
            clickModel('gpt-large');

            clickRestrict();
            clickRestrict();

            expect(tabCount('LLM models')).toBe('0 of 4');
            expect(notes()).toEqual([]);
        });

        it("leaves the other kind's tab as it was", () => {
            render('granted', { policy: ALL_GRANTED });
            clickRestrict();

            openTab('Embedding models');

            expect(tabCount('Embedding models')).toBe('All');
            expect(notes()).toEqual([]);
        });

        it('drops the note once restriction is switched off', () => {
            render('granted', { policy: ALL_GRANTED });
            clickRestrict();

            clickRestrict();

            expect(notes()).toEqual([]);
        });
    });

    it.each([
        { tier: 'granted', lines: ['No models to choose from.'] },
        {
            tier: 'enabled',
            lines: ['No models to choose from.', 'A superadmin has not granted any models of this kind.'],
        },
    ] satisfies { tier: ModelPolicyTier; lines: string[] }[])(
        'says the $tier models have nothing to choose from when no provider is offered',
        ({ tier, lines }) => {
            render(tier, { llm: [] });

            expect(emptyLines()).toEqual(lines);
        }
    );

    it('says no models match when a search finds nothing', () => {
        render('enabled');

        search('nothing-like-it');

        expect(emptyLines()).toEqual(['No models match.']);
    });

    it('saves both granted lists and says how many enabled models were removed', () => {
        render('granted');
        toggleGroup('OpenAI');
        clickModel('gpt-large');

        clickButton('Save');

        const request = expectPatch();
        expect(request.request.body).toEqual({
            granted_llm_models: [{ provider: 'anthropic', model: 'claude-large' }],
            granted_embedding_models: null,
        });
        request.flush({ ...POLICY, pruned: { llm: 1, embedding: 0 } });
        settle();

        expect(toast.success).toHaveBeenCalledWith('Granted models saved. Removed 1 model from the enabled models.');
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('saves only the enabled lists for the enabled models', () => {
        render('enabled');
        clickProviderBox('Anthropic');

        clickButton('Save');

        const request = expectPatch();
        expect(request.request.body).toEqual({
            enabled_llm_models: [
                { provider: 'openai', model: 'gpt-large' },
                { provider: 'anthropic', model: 'claude-large' },
                { provider: 'anthropic', model: 'claude-small' },
            ],
            enabled_embedding_models: null,
        });
        request.flush({ ...POLICY, pruned: { llm: 0, embedding: 0 } });
        settle();

        expect(toast.success).toHaveBeenCalledWith('Enabled models saved.');
    });

    it.each([
        {
            change: 'restriction off for LLM',
            tab: 'LLM models',
            body: { granted_llm_models: null, granted_embedding_models: null },
        },
        {
            change: 'restriction on for embedding, nothing ticked',
            tab: 'Embedding models',
            body: { granted_llm_models: POLICY.granted_llm_models, granted_embedding_models: [] },
        },
    ])('saves $change', ({ tab, body }) => {
        render('granted');
        openTab(tab);

        clickRestrict();
        clickButton('Save');

        const request = expectPatch();
        expect(request.request.body).toEqual(body);
        request.flush({ ...POLICY, pruned: { llm: 0, embedding: 0 } });
    });

    it('closes without a request when Save is pressed with nothing changed', () => {
        render('enabled');

        clickButton('Save');

        http.expectNone({ method: 'PATCH', url: POLICY_URL });
        expect(dialogRef.close).toHaveBeenCalledWith();
    });

    it('ignores Save, Cancel and Escape while a save is in flight', () => {
        render('granted');
        clickProviderBox('Anthropic');

        clickButton('Save');
        clickButton('Save');
        clickButton('Cancel');
        press(element.querySelector('.dialog')!, 'Escape');

        expect(unsavedChanges.confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).not.toHaveBeenCalled();
        expectPatch().flush({ ...POLICY, pruned: { llm: 0, embedding: 0 } });
        settle();
        expect(dialogRef.close).toHaveBeenCalledTimes(1);
    });

    it('does not save on Enter in the search field, only elsewhere in the editor', () => {
        render('granted');
        clickProviderBox('Anthropic');

        press(searchInput(), 'Enter');
        http.expectNone({ method: 'PATCH', url: POLICY_URL });

        press(element.querySelector('.dialog')!, 'Enter');
        expectPatch().flush({ ...POLICY, pruned: { llm: 0, embedding: 0 } });
    });

    it('shows the server message and stays open when the save is refused', () => {
        render('granted');
        clickProviderBox('Anthropic');

        clickButton('Save');
        expectPatch().flush(
            {
                type: 'client_error',
                errors: [
                    { code: 'invalid', detail: 'Not a catalog llm model.', attr: 'enabled_llm_models', context: null },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        settle();

        expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('Not a catalog llm model.'));
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('asks to reopen the editor when an enabled model is no longer granted', () => {
        render('enabled');
        clickProviderBox('Anthropic');

        clickButton('Save');
        expectPatch().flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'invalid',
                        detail: 'Not in the granted models.',
                        attr: 'enabled_llm_models',
                        context: null,
                    },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        settle();

        expect(toast.error).toHaveBeenCalledWith(
            'Some selected models are no longer granted. Close the editor and open it again.'
        );
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('closes on Cancel without asking when nothing changed', () => {
        render('granted');

        clickButton('Cancel');

        expect(unsavedChanges.confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledWith();
    });

    it.each([
        { answer: 'dont-save', closed: true },
        { answer: 'cancel', closed: false },
    ] satisfies { answer: UnsavedChangesResult; closed: boolean }[])(
        'asks on Cancel after a change; $answer closes: $closed',
        ({ answer, closed }) => {
            render('granted');
            clickProviderBox('Anthropic');
            unsavedChanges.confirm.mockReturnValue(of(answer));

            clickButton('Cancel');

            expect(unsavedChanges.confirm).toHaveBeenCalledTimes(1);
            expect(dialogRef.close.mock.calls.length > 0).toBe(closed);
        }
    );
});
