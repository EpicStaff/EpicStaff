import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../../services/config';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { ModelPolicyProvider, OrganizationModelPolicy } from '../../models/model-policy.model';
import { AllowedModelsViewDialogComponent } from './allowed-models-view-dialog.component';

const POLICY_URL = '/api/admin/organizations/7/model-policy/';
const LLM_MODELS_URL = `${POLICY_URL}models/?kind=llm`;
const EMBEDDING_MODELS_URL = `${POLICY_URL}models/?kind=embedding`;

// What `models/?kind=` answers: the whole catalog of the kind, grouped by provider.
const CATALOG_LLM_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['gpt-large', 'gpt-small'] },
    { provider: 'anthropic', label: 'Anthropic', models: ['claude-large'] },
];
const CATALOG_EMBEDDING_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['embed-large', 'embed-small'] },
];

const DECISION_POLICY = { enabled_decision_models: null, decision_llm_allowed: true };
const CATALOG_COUNTS = { llm: 3005, embedding: 40, decision: 12 };
// Two of the catalog's LLMs and one of its embedding models enabled.
const POLICY: OrganizationModelPolicy = {
    enabled_llm_models: [
        { provider: 'openai', model: 'gpt-large' },
        { provider: 'anthropic', model: 'claude-large' },
    ],
    enabled_embedding_models: [{ provider: 'openai', model: 'embed-large' }],
    custom_models_allowed: true,
    ...DECISION_POLICY,
    catalog_counts: CATALOG_COUNTS,
    updated_at: null,
    updated_by: null,
};

const UNRESTRICTED: OrganizationModelPolicy = {
    ...POLICY,
    enabled_llm_models: null,
    enabled_embedding_models: null,
};

// jsdom has no ResizeObserver; the overflow tooltip on the dialog title only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AllowedModelsViewDialogComponent', () => {
    let fixture: ComponentFixture<AllowedModelsViewDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: FakeDialogRef;

    /** Opens the dialog for Acme; its policy request is left open. */
    function create(): void {
        dialogRef = createFakeDialogRef();
        TestBed.configureTestingModule({
            imports: [AllowedModelsViewDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { organizationId: 7, organizationName: 'Acme' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AllowedModelsViewDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        settle();
    }

    /** Opens the dialog and answers its policy request with `policy`. */
    function render(policy: OrganizationModelPolicy): void {
        create();
        http.expectOne({ method: 'GET', url: POLICY_URL }).flush(policy);
        settle();
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function normalized(text: string | null | undefined): string {
        return (text ?? '').replace(/\s+/g, ' ').trim();
    }

    function shownText(): string {
        return normalized(element.textContent);
    }

    /** The provider group headers of the open tab, as "Label (count)". */
    function groupHeaders(): HTMLButtonElement[] {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).filter(
            (button) => !button.closest('app-tab-button') && /\(\d+\)$/.test(normalized(button.textContent))
        );
    }

    function groupLabels(): string[] {
        return groupHeaders().map((button) => normalized(button.textContent));
    }

    function openGroup(label: string): void {
        groupHeaders()
            .find((button) => normalized(button.textContent) === label)!
            .click();
        settle();
    }

    function openTab(label: string): void {
        Array.from(element.querySelectorAll<HTMLButtonElement>('app-tab-button button'))
            .find((button) => button.textContent?.includes(label))!
            .click();
        settle();
    }

    it('shows the enabled models narrowed from the catalog, grouped by provider', () => {
        render({
            ...POLICY,
            enabled_llm_models: [
                ...POLICY.enabled_llm_models!,
                // Not in the catalog answer: inconsistent data must not crash the dialog.
                { provider: 'mistral', model: 'mistral-large' },
            ],
        });
        http.expectOne(LLM_MODELS_URL).flush(CATALOG_LLM_PROVIDERS);
        settle();

        expect(shownText()).toContain('Allowed models — Acme');
        expect(groupLabels()).toEqual(['OpenAI (1)', 'Anthropic (1)']);
        // Collapsed until opened.
        expect(shownText()).not.toContain('gpt-large');

        openGroup('OpenAI (1)');

        expect(shownText()).toContain('gpt-large');
        expect(shownText()).not.toContain('gpt-small');
        expect(shownText()).not.toContain('claude-large');
        expect(shownText()).not.toContain('mistral-large');
    });

    it('shows "All catalog models" and requests no models list when the enabled lists are null', () => {
        render(UNRESTRICTED);

        http.expectNone((request) => request.url.startsWith(`${POLICY_URL}models/`));
        expect(shownText()).toContain('All catalog models');
        expect(groupLabels()).toEqual([]);

        openTab('Embedding');

        http.expectNone((request) => request.url.startsWith(`${POLICY_URL}models/`));
        expect(shownText()).toContain('All catalog models');
    });

    it('shows "No LLM models are allowed" for an empty usable list', () => {
        render({ ...POLICY, enabled_llm_models: [] });
        // Whether the dialog still asks for the provider labels is its own choice; the answer must not show models.
        http.match(LLM_MODELS_URL).forEach((request) => request.flush(CATALOG_LLM_PROVIDERS));
        settle();

        expect(shownText()).toContain('No LLM models are allowed');
        expect(groupLabels()).toEqual([]);
    });

    it.each([
        { allowed: true, text: 'Custom models: Allowed' },
        { allowed: false, text: 'Custom models: Not allowed' },
    ])('shows custom models allowed ($allowed) as "$text"', ({ allowed, text }) => {
        render({ ...UNRESTRICTED, custom_models_allowed: allowed });

        expect(shownText()).toContain(text);
    });

    it('loads the embedding list only when its tab is opened', () => {
        render(POLICY);
        http.expectOne(LLM_MODELS_URL).flush(CATALOG_LLM_PROVIDERS);
        settle();

        http.expectNone(EMBEDDING_MODELS_URL);

        openTab('Embedding');
        http.expectOne(EMBEDDING_MODELS_URL).flush(CATALOG_EMBEDDING_PROVIDERS);
        settle();

        expect(groupLabels()).toEqual(['OpenAI (1)']);
        openGroup('OpenAI (1)');
        expect(shownText()).toContain('embed-large');
        expect(shownText()).not.toContain('embed-small');
    });

    it.each([
        {
            failing: 'the policy',
            answer: () => {
                http.expectOne(POLICY_URL).flush({ message: 'Server error' }, { status: 500, statusText: 'Error' });
            },
        },
        {
            failing: 'the models list',
            answer: () => {
                http.expectOne(POLICY_URL).flush(POLICY);
                settle();
                http.expectOne(LLM_MODELS_URL).flush({ message: 'Server error' }, { status: 500, statusText: 'Error' });
            },
        },
    ])('shows an inline error when loading $failing fails', ({ answer }) => {
        create();

        answer();
        settle();

        expect(element.querySelector('[role="alert"]')).not.toBeNull();
        expect(element.querySelector('app-loading-spinner')).toBeNull();
        expect(groupLabels()).toEqual([]);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
