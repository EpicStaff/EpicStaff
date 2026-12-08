import { Dialog } from '@angular/cdk/dialog';
import { DecimalPipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, input, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ButtonComponent, LoadingSpinnerComponent, ToggleSwitchComponent } from '@shared/components';
import { filter, finalize, Observable, of, tap } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import {
    ModelPolicyEntry,
    ModelPolicyKind,
    ModelPolicyTier,
    OrganizationModelPolicy,
} from '../../models/model-policy.model';
import { AdminOrganizationsService } from '../../services/admin/organizations.service';
import { rbacErrorMessage } from '../../utils';
import {
    ALLOWED_MODELS_EDITOR_TITLE_ID,
    AllowedModelsEditorComponent,
    AllowedModelsEditorData,
} from '../allowed-models-editor/allowed-models-editor.component';

/** One kind's count in a row; `text` stands in for the count when the kind's list does not limit it. */
interface KindCount {
    kind: ModelPolicyKind;
    label: string;
    text: string | null;
    selected: number;
    total: number;
}

interface TierRow {
    tier: ModelPolicyTier;
    label: string;
    /** The Edit button's name: the visible "Edit" alone does not say which row. */
    editLabel: string;
    counts: KindCount[];
    canEdit: boolean;
}

const KIND_LABELS: Record<ModelPolicyKind, string> = { llm: 'LLM', embedding: 'Embedding' };
const KINDS: ModelPolicyKind[] = ['llm', 'embedding'];

/**
 * The organization's allowed models in Edit Organization: how many models are granted and enabled per kind, and the
 * custom-models switch. Only a superadmin edits the granted models and the switch; the editor opens per tier and saves
 * on its own, while the switch waits for the dialog's Save (`commit`).
 */
@Component({
    selector: 'app-allowed-models-section',
    templateUrl: './allowed-models-section.component.html',
    styleUrls: ['./allowed-models-section.component.scss'],
    imports: [ButtonComponent, DecimalPipe, LoadingSpinnerComponent, MatTooltip, ToggleSwitchComponent],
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
    protected readonly tierRows = computed<TierRow[]>(() => {
        const policy = this.policy();
        if (!policy) return [];
        return [
            {
                tier: 'granted',
                label: 'Granted models',
                editLabel: 'Edit granted models',
                canEdit: this.isSuperadmin,
                counts: KINDS.map((kind) =>
                    kindCount(kind, policy[`granted_${kind}_models`], policy.catalog_counts[kind], 'All models')
                ),
            },
            {
                tier: 'enabled',
                label: 'Enabled models',
                editLabel: 'Edit enabled models',
                canEdit: true,
                counts: KINDS.map((kind) => enabledCount(kind, policy)),
            },
        ];
    });

    protected readonly isSuperadmin = inject(PermissionsService).isSuperadmin;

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

    protected openEditor(tier: ModelPolicyTier): void {
        this.openEditorDialog(tier)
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

    /** Emits once when the editor of `tier` closes: `true` when it saved. */
    private openEditorDialog(tier: ModelPolicyTier): Observable<unknown> {
        const data: AllowedModelsEditorData = {
            organizationId: this.organizationId(),
            organizationName: this.organizationName(),
            tier,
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

function kindCount(
    kind: ModelPolicyKind,
    selected: ModelPolicyEntry[] | null,
    total: number,
    unlimitedText: string
): KindCount {
    return {
        kind,
        label: KIND_LABELS[kind],
        text: selected ? null : unlimitedText,
        selected: selected?.length ?? 0,
        total,
    };
}

/** Counted against the granted models, which may be every catalog model, or none. */
function enabledCount(kind: ModelPolicyKind, policy: OrganizationModelPolicy): KindCount {
    const granted = policy[`granted_${kind}_models`];
    if (granted?.length === 0) return { kind, label: KIND_LABELS[kind], text: 'None granted', selected: 0, total: 0 };
    return kindCount(
        kind,
        policy[`enabled_${kind}_models`],
        granted?.length ?? policy.catalog_counts[kind],
        granted ? 'All granted models' : 'All models'
    );
}
