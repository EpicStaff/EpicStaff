import { Dialog } from '@angular/cdk/dialog';
import { DecimalPipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, input, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ButtonComponent, LoadingSpinnerComponent, ToggleSwitchComponent } from '@shared/components';
import { filter, finalize, Observable, of, tap } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { ModelPolicyKind, OrganizationModelPolicy } from '../../models/model-policy.model';
import { AdminOrganizationsService } from '../../services/admin/organizations.service';
import { rbacErrorMessage } from '../../utils';
import {
    ALLOWED_MODELS_EDITOR_TITLE_ID,
    AllowedModelsEditorComponent,
    AllowedModelsEditorData,
} from '../allowed-models-editor/allowed-models-editor.component';

/** One kind's count; `text` stands in for the count when the kind's list does not limit it. */
interface KindCount {
    kind: ModelPolicyKind;
    label: string;
    text: string | null;
    selected: number;
    total: number;
}

const KIND_LABELS: Record<ModelPolicyKind, string> = {
    llm: 'LLM',
    embedding: 'Embedding',
    decision: 'Decision models',
};
const KINDS: ModelPolicyKind[] = ['llm', 'embedding', 'decision'];

/**
 * The organization's allowed models in Edit Organization: how many models are enabled per kind, and the custom-models
 * switch. Everyone who can open Edit Organization may change both; the editor saves on its own, while the switch waits
 * for the dialog's Save (`commit`).
 */
@Component({
    selector: 'app-allowed-models-section',
    templateUrl: './allowed-models-section.component.html',
    styleUrls: ['./allowed-models-section.component.scss'],
    imports: [ButtonComponent, DecimalPipe, LoadingSpinnerComponent, ToggleSwitchComponent],
})
export class AllowedModelsSectionComponent implements OnInit {
    readonly organizationId = input.required<number>();
    /** Shown in the editor's title. */
    readonly organizationName = input.required<string>();

    protected readonly policy = signal<OrganizationModelPolicy | null>(null);
    protected readonly isLoading = signal(false);
    /** The switch's unsaved value; kept apart from `policy` so a reload after an editor save does not undo it. */
    private readonly pendingCustomModelsAllowed = signal<boolean | null>(null);
    protected readonly customModelsAllowed = computed(
        () => this.pendingCustomModelsAllowed() ?? this.policy()?.custom_models_allowed ?? false
    );
    protected readonly enabledCounts = computed<KindCount[]>(() => {
        const policy = this.policy();
        if (!policy) return [];
        return KINDS.map((kind) => {
            const enabled = policy[`enabled_${kind}_models`];
            return {
                kind,
                label: KIND_LABELS[kind],
                text: enabled ? null : 'All models',
                selected: enabled?.length ?? 0,
                total: policy.catalog_counts[kind],
            };
        });
    });

    private readonly organizationsApi = inject(AdminOrganizationsService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly dialog = inject(Dialog);

    ngOnInit(): void {
        this.reload();
    }

    /** Saves the custom-models switch on the dialog's Save; emits `null` without a request when it is unchanged. */
    commit(organizationId: number): Observable<OrganizationModelPolicy | null> {
        const allowed = this.pendingCustomModelsAllowed();
        if (allowed === null || allowed === this.policy()?.custom_models_allowed) return of(null);
        return this.organizationsApi
            .updateModelPolicy(organizationId, { custom_models_allowed: allowed })
            .pipe(tap((policy) => this.policy.set(policy)));
    }

    protected openEditor(): void {
        this.openEditorDialog()
            .pipe(
                filter((saved) => saved === true),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.reload());
    }

    protected onCustomModelsToggled(allowed: boolean): void {
        this.pendingCustomModelsAllowed.set(allowed);
    }

    /** Reads the policy again, e.g. after the editor saved it. */
    private reload(): void {
        this.isLoading.set(true);
        this.organizationsApi
            .getModelPolicy(this.organizationId())
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isLoading.set(false))
            )
            .subscribe({
                next: (policy) => this.policy.set(policy),
                error: (err: HttpErrorResponse) =>
                    this.toast.error(rbacErrorMessage(err, 'Failed to load allowed models.')),
            });
    }

    /** Emits once when the editor closes: `true` when it saved. */
    private openEditorDialog(): Observable<unknown> {
        const data: AllowedModelsEditorData = {
            organizationId: this.organizationId(),
            organizationName: this.organizationName(),
        };
        // full screen and closed only from inside, like Edit Organization, which this opens on top of
        return this.dialog.open(AllowedModelsEditorComponent, {
            width: 'calc(100vw - 2rem)',
            height: 'calc(100vh - 2rem)',
            disableClose: true,
            ariaLabelledBy: ALLOWED_MODELS_EDITOR_TITLE_ID,
            data,
        }).closed;
    }
}
