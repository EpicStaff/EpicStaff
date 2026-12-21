import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { OrganizationModelPolicy } from '../../models/model-policy.model';
import { AllowedModelsSectionComponent } from './allowed-models-section.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const POLICY_URL = '/api/admin/organizations/7/model-policy/';
const TWO_ENABLED_LLMS: OrganizationModelPolicy['enabled_llm_models'] = [
    { provider: 'openai', model: 'gpt-large' },
    { provider: 'anthropic', model: 'claude-large' },
];

const ONE_ENABLED_DECISION = {
    enabled_decision_models: [{ provider: 'typesafe', model: 'typesafe/jev-1.14.0' }],
    decision_llm_allowed: true,
};
const CATALOG_COUNTS = { llm: 3005, embedding: 40, decision: 12 };
// One of 3,005 LLMs enabled; none of 40 embeddings; one of 12 decision models.
const POLICY: OrganizationModelPolicy = {
    enabled_llm_models: [{ provider: 'openai', model: 'gpt-large' }],
    enabled_embedding_models: [],
    custom_models_allowed: true,
    ...ONE_ENABLED_DECISION,
    catalog_counts: CATALOG_COUNTS,
    updated_at: null,
    updated_by: null,
};

describe('AllowedModelsSectionComponent', () => {
    let fixture: ComponentFixture<AllowedModelsSectionComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let toast: { success: Mock; error: Mock };
    /** Emits what the open editor closes with. */
    let editorClosed: Subject<unknown>;

    /** Creates the section; its policy request is left open. */
    function create(): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        toast = { success: vi.fn(), error: vi.fn() };
        editorClosed = new Subject<unknown>();
        TestBed.configureTestingModule({
            imports: [AllowedModelsSectionComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ToastService, useValue: toast },
                // the editor is a dialog of its own, with its own spec; here only what it closes with matters
                { provide: Dialog, useValue: { open: () => ({ closed: editorClosed }) } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AllowedModelsSectionComponent);
        fixture.componentRef.setInput('organizationId', 7);
        fixture.componentRef.setInput('organizationName', 'Acme');
        element = fixture.nativeElement as HTMLElement;
        settle();
    }

    function render(policy: OrganizationModelPolicy = POLICY): void {
        create();
        http.expectOne({ method: 'GET', url: POLICY_URL }).flush(policy);
        settle();
    }

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function row(name: string): HTMLElement {
        const found = Array.from(element.querySelectorAll<HTMLElement>('.allowed-models__row')).find(
            (candidate) => candidate.querySelector('.allowed-models__name')?.textContent?.trim() === name
        );
        if (!found) throw new Error(`No row "${name}"`);
        return found;
    }

    /** The count of each kind in the "Enabled models" row, e.g. "LLM 1 of 3,005". */
    function enabledCounts(): string[] {
        return Array.from(row('Enabled models').querySelectorAll('.allowed-models__count'), (count) =>
            count.textContent!.replace(/\s+/g, ' ').trim()
        );
    }

    function editButton(label: string): HTMLButtonElement | null {
        return element.querySelector<HTMLButtonElement>(`app-button button[aria-label="${label}"]`);
    }

    function customModelsSwitch(): HTMLInputElement {
        return element.querySelector<HTMLInputElement>('app-toggle-switch input[type="checkbox"]')!;
    }

    it.each([
        {
            case: 'restricted lists',
            policy: POLICY,
            counts: ['LLM 1 of 3,005', 'Embedding 0 of 40', 'Decision models 1 of 12'],
        },
        {
            case: 'unrestricted lists',
            policy: {
                ...POLICY,
                enabled_llm_models: null,
                enabled_embedding_models: null,
                enabled_decision_models: null,
            },
            counts: ['LLM All models', 'Embedding All models', 'Decision models All models'],
        },
    ])('counts the enabled models against the catalog: $case', ({ policy, counts }) => {
        render(policy);

        expect(enabledCounts()).toEqual(counts);
    });

    it('reads the policy again only after the editor saved', () => {
        render();

        editButton('Edit enabled models')!.click();
        editorClosed.next(undefined);
        editorClosed.complete();
        settle();
        http.expectNone({ method: 'GET', url: POLICY_URL });

        editorClosed = new Subject<unknown>();
        editButton('Edit enabled models')!.click();
        editorClosed.next(true);
        editorClosed.complete();
        settle();
        http.expectOne({ method: 'GET', url: POLICY_URL }).flush({
            ...POLICY,
            enabled_llm_models: TWO_ENABLED_LLMS,
        });
        settle();

        expect(enabledCounts()).toContain('LLM 2 of 3,005');
    });

    it('keeps a pressed switch unsaved, also when the policy is read again after an editor save', () => {
        render();

        customModelsSwitch().click();
        settle();
        editButton('Edit enabled models')!.click();
        editorClosed.next(true);
        editorClosed.complete();
        settle();
        http.expectOne({ method: 'GET', url: POLICY_URL }).flush({
            ...POLICY,
            enabled_llm_models: TWO_ENABLED_LLMS,
        });
        settle();

        http.expectNone({ method: 'PATCH', url: POLICY_URL });
        expect(toast.success).not.toHaveBeenCalled();
        expect(customModelsSwitch().checked).toBe(false);
        expect(enabledCounts()).toContain('LLM 2 of 3,005');
    });

    // No PermissionsService is provided: what an organization editor can do must not depend on being a superadmin.
    it('lets an organization editor who is not a superadmin edit the enabled models and press the switch', () => {
        render();

        expect(editButton('Edit enabled models')).not.toBeNull();
        expect(customModelsSwitch().disabled).toBe(false);
    });

    describe("commit, on the dialog's Save", () => {
        function commit(): { emitted: unknown[]; error: unknown } {
            const result: { emitted: unknown[]; error: unknown } = { emitted: [], error: null };
            fixture.componentInstance.commit(7).subscribe({
                next: (policy) => result.emitted.push(policy),
                error: (err: unknown) => (result.error = err),
            });
            return result;
        }

        it.each([
            { case: 'the switch was not pressed', presses: 0 },
            { case: 'the switch was pressed and back', presses: 2 },
        ])('sends nothing when $case', ({ presses }) => {
            render();
            for (let press = 0; press < presses; press++) {
                customModelsSwitch().click();
                settle();
            }

            const { emitted } = commit();

            http.expectNone({ method: 'PATCH', url: POLICY_URL });
            expect(emitted).toEqual([null]);
        });

        it('saves the pressed switch once', () => {
            render();
            customModelsSwitch().click();
            settle();
            const saved = { ...POLICY, custom_models_allowed: false };

            const { emitted } = commit();
            const request = http.expectOne({ method: 'PATCH', url: POLICY_URL });
            expect(request.request.body).toEqual({ custom_models_allowed: false });
            request.flush(saved);

            expect(emitted).toEqual([saved]);
            expect(commit().emitted).toEqual([null]);
            http.expectNone({ method: 'PATCH', url: POLICY_URL });
        });

        it('passes a failed save on and keeps the switch as pressed', () => {
            render();
            customModelsSwitch().click();
            settle();

            const result = commit();
            http.expectOne({ method: 'PATCH', url: POLICY_URL }).flush(
                { message: 'Server error' },
                { status: 500, statusText: 'Internal Server Error' }
            );
            settle();

            expect(result.emitted).toEqual([]);
            expect(result.error).toMatchObject({ status: 500 });
            expect(customModelsSwitch().checked).toBe(false);
        });
    });

    it('says the policy could not be loaded when the request fails', () => {
        create();

        http.expectOne(POLICY_URL).flush({ message: 'Server error' }, { status: 500, statusText: 'Error' });
        settle();

        expect(element.textContent).toContain('Allowed models could not be loaded.');
        expect(customModelsSwitch()).toBeNull();
    });
});
