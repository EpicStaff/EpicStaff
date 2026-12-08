import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { ModelPolicyProvider, OrganizationModelPolicy } from '../../models/model-policy.model';
import { AllowedModelsViewDialogComponent } from './allowed-models-view-dialog.component';

const POLICY_URL = '/api/admin/organizations/7/model-policy/';
const LLM_MODELS_URL = `${POLICY_URL}models/?kind=llm&tier=enabled`;
const EMBEDDING_MODELS_URL = `${POLICY_URL}models/?kind=embedding&tier=enabled`;

// What `models/?tier=enabled` answers: the organization's granted models, grouped by provider.
const GRANTED_LLM_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['gpt-large', 'gpt-small'] },
    { provider: 'anthropic', label: 'Anthropic', models: ['claude-large'] },
];
const GRANTED_EMBEDDING_PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['embed-large'] },
];

// Three LLMs and one embedding model granted; the organization has not narrowed them down.
const POLICY: OrganizationModelPolicy = {
    granted_llm_models: [
        { provider: 'openai', model: 'gpt-large' },
        { provider: 'openai', model: 'gpt-small' },
        { provider: 'anthropic', model: 'claude-large' },
    ],
    granted_embedding_models: [{ provider: 'openai', model: 'embed-large' }],
    enabled_llm_models: null,
    enabled_embedding_models: null,
    custom_models_allowed: true,
    catalog_counts: { llm: 3005, embedding: 40 },
    updated_at: null,
    updated_by: null,
};

const UNRESTRICTED: OrganizationModelPolicy = {
    ...POLICY,
    granted_llm_models: null,
    granted_embedding_models: null,
    enabled_llm_models: null,
    enabled_embedding_models: null,
};

describe('AllowedModelsViewDialogComponent', () => {
    let fixture: ComponentFixture<AllowedModelsViewDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock };

    /** Opens the dialog for Acme; its policy request is left open. */
    function create(): void {
        dialogRef = { close: vi.fn() };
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

    afterEach(() => {
        http.verify();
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

    it('shows the granted models when enabled is unrestricted', () => {
        render(POLICY);
        http.expectOne(LLM_MODELS_URL).flush(GRANTED_LLM_PROVIDERS);
        settle();

        expect(shownText()).toContain('Allowed models — Acme');
        expect(groupLabels()).toEqual(['OpenAI (2)', 'Anthropic (1)']);
        // Collapsed until opened.
        expect(shownText()).not.toContain('gpt-large');

        openGroup('OpenAI (2)');

        expect(shownText()).toContain('gpt-large');
        expect(shownText()).toContain('gpt-small');
        expect(shownText()).not.toContain('claude-large');
    });

    it('shows only enabled models when enabled is restricted', () => {
        render({
            ...POLICY,
            enabled_llm_models: [
                { provider: 'openai', model: 'gpt-large' },
                // Its provider is not in the models response: inconsistent data must not crash the dialog.
                { provider: 'mistral', model: 'mistral-large' },
            ],
        });
        http.expectOne(LLM_MODELS_URL).flush(GRANTED_LLM_PROVIDERS);
        settle();

        expect(groupLabels()).toEqual(['OpenAI (1)']);

        openGroup('OpenAI (1)');

        expect(shownText()).toContain('gpt-large');
        expect(shownText()).not.toContain('gpt-small');
        expect(shownText()).not.toContain('mistral-large');
    });

    it('shows "All catalog models" and requests no models list when both lists are unrestricted', () => {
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
        http.match(LLM_MODELS_URL).forEach((request) => request.flush(GRANTED_LLM_PROVIDERS));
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
        http.expectOne(LLM_MODELS_URL).flush(GRANTED_LLM_PROVIDERS);
        settle();

        http.expectNone(EMBEDDING_MODELS_URL);

        openTab('Embedding');
        http.expectOne(EMBEDDING_MODELS_URL).flush(GRANTED_EMBEDDING_PROVIDERS);
        settle();

        expect(groupLabels()).toEqual(['OpenAI (1)']);
        openGroup('OpenAI (1)');
        expect(shownText()).toContain('embed-large');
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
