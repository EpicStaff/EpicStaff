import { Dialog } from '@angular/cdk/dialog';
import { DecimalPipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, input, OnInit, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ButtonComponent, LoadingSpinnerComponent, ToggleSwitchComponent } from '@shared/components';
import { filter, finalize, Observable } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../../core/interceptors/forbidden-interceptor-handled.util';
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
 * custom-models switch. Only a superadmin edits the granted models and the switch; the editor opens per tier.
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

    private readonly customModelsSwitch = viewChild(ToggleSwitchComponent);

    protected readonly policy = signal<OrganizationModelPolicy | null>(null);
    protected readonly isLoading = signal(false);
    /** From a switch press until the save is answered: further presses are ignored. */
    protected readonly isSavingCustomModels = signal(false);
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
    /** Counts the switch's saves: a policy read requested before the latest one must not undo the switch. */
    private customModelsSaves = 0;

    ngOnInit(): void {
        this.reload();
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
        if (this.isSavingCustomModels()) {
            // the switch flips itself on a press; it keeps showing the value being saved
            this.customModelsSwitch()?.writeValue(!allowed);
            return;
        }
        this.isSavingCustomModels.set(true);
        this.customModelsSaves += 1;
        this.organizationsApi
            .updateModelPolicy(this.organizationId(), { custom_models_allowed: allowed })
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isSavingCustomModels.set(false))
            )
            .subscribe({
                next: (policy) => {
                    this.policy.set(policy);
                    this.toast.success(allowed ? 'Custom models are allowed.' : 'Custom models are not allowed.');
                },
                error: (err: unknown) => {
                    this.customModelsSwitch()?.writeValue(!allowed);
                    if (!wasHandledByForbiddenInterceptor(err)) {
                        this.toast.error(rbacErrorMessage(err, 'Failed to change custom models.'));
                    }
                },
            });
    }

    /** Reads the policy again, e.g. after the editor saved it. */
    private reload(): void {
        const savesAtRequest = this.customModelsSaves;
        this.isLoading.set(true);
        this.organizationsApi
            .getModelPolicy(this.organizationId())
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isLoading.set(false))
            )
            .subscribe({
                next: (policy) => {
                    const shown = this.policy();
                    // the switch was saved after this read was sent: its answer is older than the switch shown
                    const isStale = savesAtRequest !== this.customModelsSaves && shown !== null;
                    this.policy.set(
                        isStale ? { ...policy, custom_models_allowed: shown.custom_models_allowed } : policy
                    );
                },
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
