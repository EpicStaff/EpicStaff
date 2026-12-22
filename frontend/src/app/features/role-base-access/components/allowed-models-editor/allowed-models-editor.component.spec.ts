import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { UnsavedChangesDialogService, UnsavedChangesResult } from '@shared/components';
import { of, Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { ModelPolicyProvider, OrganizationModelPolicy } from '../../models/model-policy.model';
import { AllowedModelsEditorComponent, AllowedModelsEditorData } from './allowed-models-editor.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const POLICY_URL = '/api/admin/organizations/7/model-policy/';
const SEARCH_SETTLE_MS = 200;
const RESTRICT_SWITCH = 'Restrict to selected models';
const LLM_SWITCH = 'LLM in decision models allowed';

const LLM_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['gpt-large', 'gpt-small'] },
    { provider: 'anthropic', label: 'Anthropic', models: ['claude-large', 'claude-small'] },
];
const EMBEDDING_PROVIDERS: ModelPolicyProvider[] = [{ provider: 'openai', label: 'OpenAI', models: ['embed-large'] }];
const DECISION_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'typesafe', label: 'TypeSafe', models: ['typesafe/jev-1.13.0', 'typesafe/jev-1.14.0'] },
];
// "wide-" matches the 200 Bulk models; "wide" also matches Spare's one: 201 across two groups.
const WIDE_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'bulk', label: 'Bulk', models: Array.from({ length: 200 }, (_, index) => `wide-${index}`) },
    { provider: 'spare', label: 'Spare', models: ['wider'] },
];

const DECISION_POLICY = { enabled_decision_models: null, decision_llm_allowed: true };
const CATALOG_COUNTS = { llm: 4, embedding: 1, decision: 2 };
// One model of each LLM provider is enabled; every embedding and decision model is enabled.
const POLICY: OrganizationModelPolicy = {
    enabled_llm_models: [
        { provider: 'openai', model: 'gpt-large' },
        { provider: 'anthropic', model: 'claude-large' },
    ],
    enabled_embedding_models: null,
    custom_models_allowed: true,
    ...DECISION_POLICY,
    catalog_counts: CATALOG_COUNTS,
    updated_at: null,
    updated_by: null,
};

describe('AllowedModelsEditorComponent', () => {
    let fixture: ComponentFixture<AllowedModelsEditorComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: {
        close: Mock;
        disableClose: boolean;
        keydownEvents: Subject<KeyboardEvent>;
        backdropClick: Subject<MouseEvent>;
    };
    let toast: { success: Mock; error: Mock };
    let unsavedChanges: { confirm: Mock };

    /** Creates the editor; its load requests are left open. */
    function create(): void {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = {
            close: vi.fn(),
            disableClose: false,
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
        toast = { success: vi.fn(), error: vi.fn() };
        unsavedChanges = { confirm: vi.fn() };
        const data: AllowedModelsEditorData = { organizationId: 7, organizationName: 'Acme' };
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

    function render({
        llm = LLM_PROVIDERS,
        policy = POLICY,
    }: { llm?: ModelPolicyProvider[]; policy?: OrganizationModelPolicy } = {}): void {
        create();
        http.expectOne(POLICY_URL).flush(policy);
        http.expectOne(`${POLICY_URL}models/?kind=llm`).flush(llm);
        http.expectOne(`${POLICY_URL}models/?kind=embedding`).flush(EMBEDDING_PROVIDERS);
        http.expectOne(`${POLICY_URL}models/?kind=decision`).flush(DECISION_PROVIDERS);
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

    function switchLabelled(label: string): HTMLInputElement | null {
        return element.querySelector<HTMLInputElement>(`app-toggle-switch input[aria-label="${label}"]`);
    }

    function clickSwitch(label: string): void {
        switchLabelled(label)!.click();
        settle();
    }

    function clickRestrict(): void {
        clickSwitch(RESTRICT_SWITCH);
    }

    function openTab(label: string): void {
        const tab = Array.from(element.querySelectorAll<HTMLButtonElement>('app-tab-button button')).find((button) =>
            button.textContent?.includes(label)
        );
        if (!tab) throw new Error(`No tab "${label}"`);
        tab.click();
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
        Array.from(element.querySelectorAll<HTMLButtonElement>('header app-button button'))
            .find((button) => button.textContent?.trim() === label)!
            .click();
        settle();
    }

    function press(target: Element, key: string): void {
        target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
        settle();
    }

    function expectPatch(): TestRequest {
        return http.expectOne({ method: 'PATCH', url: POLICY_URL });
    }

    it('renders no model rows for a collapsed provider', () => {
        render();

        expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);
        expect(modelNames()).toEqual([]);

        toggleGroup('OpenAI');

        expect(modelNames()).toEqual(['gpt-large', 'gpt-small']);
        expect(group('OpenAI').querySelector('.group__toggle')!.getAttribute('aria-expanded')).toBe('true');
    });

    it('says the models could not be loaded when a load request fails', () => {
        create();

        http.expectOne(POLICY_URL).flush(
            { type: 'server_error', errors: [{ code: 'error', detail: 'Server error', attr: null, context: null }] },
            { status: 500, statusText: 'Error' }
        );
        // the failed load drops the other requests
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
        render();

        search(example.term);

        expect(groupLabels()).toEqual(example.providers);
        expect(modelNames()).toEqual(example.models);
    });

    it('filters the list only once the search term has settled', () => {
        render();

        type('anthrop');
        expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);

        vi.advanceTimersByTime(SEARCH_SETTLE_MS);
        settle();
        expect(groupLabels()).toEqual(['Anthropic']);
    });

    it('opens no group for a one-character term and shows each provider its matches', () => {
        render();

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
            render({ llm: WIDE_PROVIDERS });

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
        render();
        search('small');

        toggleGroup('OpenAI');
        expect(modelNames()).toEqual(['claude-small']);

        toggleGroup('OpenAI');
        expect(modelNames()).toEqual(['gpt-small', 'claude-small']);
    });

    it('a header click during a broad search opens that group', () => {
        render({ llm: WIDE_PROVIDERS });
        search('wide');

        toggleGroup('Spare');

        expect(modelNames()).toEqual(['wider']);
    });

    describe('"Hide providers with no selected models"', () => {
        // OpenAI has one of its two models ticked; Anthropic has none.
        const OPENAI_ONLY: OrganizationModelPolicy = {
            ...POLICY,
            enabled_llm_models: [{ provider: 'openai', model: 'gpt-large' }],
        };

        it('hides a provider with no ticked model and shows every model of one with a tick', () => {
            render({ policy: OPENAI_ONLY });

            clickHideUnselectedProviders();
            toggleGroup('OpenAI');

            expect(groupLabels()).toEqual(['OpenAI']);
            expect(modelNames()).toEqual(['gpt-large', 'gpt-small']);
        });

        it('searches only the providers it keeps, unticked models included', () => {
            render({ policy: OPENAI_ONLY });
            clickHideUnselectedProviders();

            search('small');

            expect(groupLabels()).toEqual(['OpenAI']);
            expect(modelNames()).toEqual(['gpt-small']);
        });

        it('keeps a provider whose last tick is removed in view until the filter is switched on again', () => {
            render();
            clickHideUnselectedProviders();
            toggleGroup('OpenAI');

            clickModel('gpt-large');

            expect(groupLabels()).toEqual(['OpenAI', 'Anthropic']);

            clickHideUnselectedProviders();
            clickHideUnselectedProviders();

            expect(groupLabels()).toEqual(['Anthropic']);
        });
    });

    it('warns when a restricted kind has no model ticked', () => {
        render();

        clickProviderBox('OpenAI');
        clickProviderBox('OpenAI');
        clickProviderBox('Anthropic');
        clickProviderBox('Anthropic');

        expect(warnings()).toEqual(['No LLM models selected: members will not be able to use any LLM model.']);
    });

    it('warns about the enabled embedding models once restricted with none ticked', () => {
        render();
        openTab('Embedding models');
        expect(warnings()).toEqual([]);

        clickRestrict();

        expect(warnings()).toEqual([
            'No embedding models selected: members will not be able to use any embedding model.',
        ]);
    });

    it('warns on open when the stored enabled list is empty', () => {
        render({ policy: { ...POLICY, enabled_llm_models: [] } });

        expect(warnings()).toEqual(['No LLM models selected: members will not be able to use any LLM model.']);
    });

    it('says there is nothing to choose from when no provider is offered', () => {
        render({ llm: [] });

        expect(emptyLines()).toEqual(['No models to choose from.']);
    });

    it('says no models match when a search finds nothing', () => {
        render();

        search('nothing-like-it');

        expect(emptyLines()).toEqual(['No models match.']);
    });

    it('shows the LLM switch with its loaded value on the Decision models tab only', () => {
        render();
        expect(switchLabelled(LLM_SWITCH)).toBeNull();

        openTab('Embedding models');
        expect(switchLabelled(LLM_SWITCH)).toBeNull();

        openTab('Decision models');
        expect(switchLabelled(LLM_SWITCH)!.checked).toBe(true);
    });

    // Each save below sends only what changed: an unchanged value sent along would undo another admin's change.
    it('saves only the enabled decision models when only they changed', () => {
        render();
        openTab('Decision models');
        clickRestrict();
        toggleGroup('TypeSafe');
        clickModel('typesafe/jev-1.14.0');

        clickButton('Save');

        const request = expectPatch();
        expect(request.request.body).toEqual({
            enabled_decision_models: [{ provider: 'typesafe', model: 'typesafe/jev-1.14.0' }],
        });
        request.flush(POLICY);
    });

    it('saves only the changed list and closes as saved', () => {
        render();
        clickProviderBox('Anthropic');

        clickButton('Save');

        const request = expectPatch();
        expect(request.request.body).toEqual({
            enabled_llm_models: [
                { provider: 'openai', model: 'gpt-large' },
                { provider: 'anthropic', model: 'claude-large' },
                { provider: 'anthropic', model: 'claude-small' },
            ],
        });
        request.flush(POLICY);
        settle();

        expect(toast.success).toHaveBeenCalledWith('Enabled models saved.');
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it.each([
        {
            change: 'restriction off for LLM',
            tab: 'LLM models',
            pressed: RESTRICT_SWITCH,
            changed: { enabled_llm_models: null },
        },
        {
            change: 'restriction on for embedding, nothing ticked',
            tab: 'Embedding models',
            pressed: RESTRICT_SWITCH,
            changed: { enabled_embedding_models: [] },
        },
        {
            change: 'LLM in decision models off, with the decision model restriction off',
            tab: 'Decision models',
            pressed: LLM_SWITCH,
            changed: { decision_llm_allowed: false },
        },
    ])('saves $change, and nothing else', ({ tab, pressed, changed }) => {
        render();
        openTab(tab);

        clickSwitch(pressed);
        clickButton('Save');

        const request = expectPatch();
        expect(request.request.body).toEqual(changed);
        request.flush(POLICY);
    });

    it('closes without a request when Save is pressed with nothing changed', () => {
        render();

        clickButton('Save');

        http.expectNone({ method: 'PATCH', url: POLICY_URL });
        expect(dialogRef.close).toHaveBeenCalledWith();
    });

    it('ignores Save, Cancel and Escape while a save is in flight', () => {
        render();
        clickProviderBox('Anthropic');

        clickButton('Save');
        clickButton('Save');
        clickButton('Cancel');
        press(element.querySelector('app-dialog-shell')!, 'Escape');

        expect(unsavedChanges.confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).not.toHaveBeenCalled();
        expectPatch().flush(POLICY);
        settle();
        expect(dialogRef.close).toHaveBeenCalledTimes(1);
    });

    it('does not save on Enter in the search field, only elsewhere in the editor', () => {
        render();
        clickProviderBox('Anthropic');

        press(searchInput(), 'Enter');
        http.expectNone({ method: 'PATCH', url: POLICY_URL });

        press(element.querySelector('app-dialog-shell')!, 'Enter');
        expectPatch().flush(POLICY);
    });

    it('shows the server message and stays open when the save is refused', () => {
        render();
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

    it('closes on Cancel without asking when nothing changed', () => {
        render();

        clickButton('Cancel');

        expect(unsavedChanges.confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledWith(undefined);
    });

    // 'save' saves from the question itself (its onSave), then closes as saved; 'cancel' keeps the edits open.
    it.each<{ trigger: string; dismiss: () => void; answer: UnsavedChangesResult; closedWith: unknown[][] }>([
        { trigger: 'Cancel', dismiss: () => clickButton('Cancel'), answer: 'save', closedWith: [[true]] },
        { trigger: 'Cancel', dismiss: () => clickButton('Cancel'), answer: 'dont-save', closedWith: [[undefined]] },
        { trigger: 'Cancel', dismiss: () => clickButton('Cancel'), answer: 'cancel', closedWith: [] },
        {
            trigger: 'Escape',
            dismiss: () => press(element.querySelector('app-dialog-shell')!, 'Escape'),
            answer: 'dont-save',
            closedWith: [[undefined]],
        },
        {
            trigger: 'a backdrop click',
            dismiss: () => {
                dialogRef.backdropClick.next(new MouseEvent('click'));
                settle();
            },
            answer: 'dont-save',
            closedWith: [[undefined]],
        },
    ])('asks on $trigger after a change; $answer closes with $closedWith', ({ dismiss, answer, closedWith }) => {
        render();
        clickProviderBox('Anthropic');
        unsavedChanges.confirm.mockReturnValue(of(answer));

        dismiss();

        expect(unsavedChanges.confirm).toHaveBeenCalledTimes(1);
        expect(dialogRef.close.mock.calls).toEqual(closedWith);
    });

    it('asks on Cancel when only the LLM switch changed, and closes without asking once it is pressed back', () => {
        render();
        unsavedChanges.confirm.mockReturnValue(of('cancel' satisfies UnsavedChangesResult));
        openTab('Decision models');

        clickSwitch(LLM_SWITCH);
        clickButton('Cancel');
        expect(unsavedChanges.confirm).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).not.toHaveBeenCalled();

        clickSwitch(LLM_SWITCH);
        clickButton('Cancel');
        expect(unsavedChanges.confirm).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).toHaveBeenCalledWith(undefined);
    });
});
