import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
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

// Two of 3,005 LLMs granted, one of them enabled; embeddings granted in full, none enabled.
const POLICY: OrganizationModelPolicy = {
    granted_llm_models: [
        { provider: 'openai', model: 'gpt-large' },
        { provider: 'anthropic', model: 'claude-large' },
    ],
    granted_embedding_models: null,
    enabled_llm_models: [{ provider: 'openai', model: 'gpt-large' }],
    enabled_embedding_models: [],
    custom_models_allowed: true,
    catalog_counts: { llm: 3005, embedding: 40 },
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
    function create(isSuperadmin: boolean): void {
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
                { provide: PermissionsService, useValue: { isSuperadmin } },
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

    function render(isSuperadmin: boolean, policy: OrganizationModelPolicy = POLICY): void {
        create(isSuperadmin);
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

    function rowText(name: string): string {
        const row = Array.from(element.querySelectorAll<HTMLElement>('.allowed-models__row')).find(
            (candidate) => candidate.querySelector('.allowed-models__name')?.textContent?.trim() === name
        )!;
        return row.querySelector('.allowed-models__meta')!.textContent!.replace(/\s+/g, ' ').trim();
    }

    function editButton(label: string): HTMLButtonElement | null {
        return element.querySelector<HTMLButtonElement>(`app-button button[aria-label="${label}"]`);
    }

    function customModelsSwitch(): HTMLInputElement {
        return element.querySelector<HTMLInputElement>('app-toggle-switch input[type="checkbox"]')!;
    }

    it('counts the granted models against the catalog and the enabled ones against the granted', () => {
        render(true);

        expect(rowText('Granted models')).toBe('LLM 2 of 3,005 Embedding All models');
        expect(rowText('Enabled models')).toBe('LLM 1 of 2 Embedding 0 of 40');
    });

    it.each([
        {
            case: 'nothing restricted',
            granted: null,
            enabled: null,
            grantedText: 'LLM All models',
            enabledText: 'LLM All models',
        },
        {
            case: 'some granted, enabled not restricted',
            granted: POLICY.granted_llm_models,
            enabled: null,
            grantedText: 'LLM 2 of 3,005',
            enabledText: 'LLM All granted models',
        },
        {
            case: 'nothing granted, enabled not restricted',
            granted: [],
            enabled: null,
            grantedText: 'LLM 0 of 3,005',
            enabledText: 'LLM None granted',
        },
    ] satisfies {
        case: string;
        granted: OrganizationModelPolicy['granted_llm_models'];
        enabled: OrganizationModelPolicy['enabled_llm_models'];
        grantedText: string;
        enabledText: string;
    }[])('$case: the enabled row reads $enabledText', ({ granted, enabled, grantedText, enabledText }) => {
        render(true, {
            ...POLICY,
            granted_llm_models: granted,
            enabled_llm_models: enabled,
            granted_embedding_models: null,
            enabled_embedding_models: null,
        });

        expect(rowText('Granted models')).toBe(`${grantedText} Embedding All models`);
        expect(rowText('Enabled models')).toBe(`${enabledText} Embedding All models`);
    });

    it('reads the policy again only after the editor saved', () => {
        render(true);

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
            enabled_llm_models: POLICY.granted_llm_models,
        });
        settle();

        expect(rowText('Enabled models')).toBe('LLM 2 of 2 Embedding 0 of 40');
    });

    it('keeps a pressed switch unsaved, also when the policy is read again after an editor save', () => {
        render(true);

        customModelsSwitch().click();
        settle();
        editButton('Edit enabled models')!.click();
        editorClosed.next(true);
        editorClosed.complete();
        settle();
        http.expectOne({ method: 'GET', url: POLICY_URL }).flush({
            ...POLICY,
            enabled_llm_models: POLICY.granted_llm_models,
        });
        settle();

        http.expectNone({ method: 'PATCH', url: POLICY_URL });
        expect(toast.success).not.toHaveBeenCalled();
        expect(customModelsSwitch().checked).toBe(false);
        expect(rowText('Enabled models')).toBe('LLM 2 of 2 Embedding 0 of 40');
    });

    it.each([
        { isSuperadmin: true, grantedEdit: true, switchDisabled: false },
        { isSuperadmin: false, grantedEdit: false, switchDisabled: true },
    ])(
        'a superadmin ($isSuperadmin) edits the granted models and the switch; anyone edits the enabled models',
        ({ isSuperadmin, grantedEdit, switchDisabled }) => {
            render(isSuperadmin);

            expect(editButton('Edit granted models') !== null).toBe(grantedEdit);
            expect(editButton('Edit enabled models')).not.toBeNull();
            expect(customModelsSwitch().disabled).toBe(switchDisabled);
        }
    );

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
            render(true);
            for (let press = 0; press < presses; press++) {
                customModelsSwitch().click();
                settle();
            }

            const { emitted } = commit();

            http.expectNone({ method: 'PATCH', url: POLICY_URL });
            expect(emitted).toEqual([null]);
        });

        it('saves the pressed switch once', () => {
            render(true);
            customModelsSwitch().click();
            settle();
            const saved = { ...POLICY, custom_models_allowed: false, pruned: { llm: 0, embedding: 0 } };

            const { emitted } = commit();
            const request = http.expectOne({ method: 'PATCH', url: POLICY_URL });
            expect(request.request.body).toEqual({ custom_models_allowed: false });
            request.flush(saved);

            expect(emitted).toEqual([saved]);
            expect(commit().emitted).toEqual([null]);
            http.expectNone({ method: 'PATCH', url: POLICY_URL });
        });

        it('passes a failed save on and keeps the switch as pressed', () => {
            render(true);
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
        create(true);

        http.expectOne(POLICY_URL).flush({ message: 'Server error' }, { status: 500, statusText: 'Error' });
        settle();

        expect(element.textContent).toContain('Allowed models could not be loaded.');
        expect(customModelsSwitch()).toBeNull();
    });
});
