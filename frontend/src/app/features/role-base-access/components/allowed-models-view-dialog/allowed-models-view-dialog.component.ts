import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, LoadingSpinnerComponent, TabButtonComponent } from '@shared/components';
import { getProviderHeadingIcon, getProviderIconPath } from '@shared/utils';

import { ModelPolicyKind, ModelPolicyProvider, OrganizationModelPolicy } from '../../models/model-policy.model';
import { AdminOrganizationsService } from '../../services/admin/organizations.service';

export const ALLOWED_MODELS_VIEW_DIALOG_TITLE_ID = 'allowed-models-view-dialog-title';

export interface AllowedModelsViewDialogData {
    organizationId: number;
    organizationName: string;
}

/** One kind's provider list: requested on the first visit to its tab, kept once it arrives. */
type ProvidersLoad = 'loading' | 'failed' | ModelPolicyProvider[];

interface ProviderGroup {
    provider: string;
    label: string;
    icon: string;
    isTinted: boolean;
    listId: string;
    expanded: boolean;
    models: string[];
}

/** What the open tab shows. */
type KindView =
    | { state: 'loading' }
    | { state: 'failed' }
    | { state: 'all' }
    | { state: 'groups'; groups: ProviderGroup[] };

const TABS: { kind: ModelPolicyKind; label: string; emptyText: string }[] = [
    { kind: 'llm', label: 'LLM', emptyText: 'No LLM models are allowed' },
    { kind: 'embedding', label: 'Embedding', emptyText: 'No embedding models are allowed' },
];

/**
 * The models the organization's members can use: the enabled list when it is restricted, else the granted list,
 * else every catalog model ('all'). `providers` is the `models/?tier=enabled` answer, which is the granted models;
 * an enabled entry whose provider it lacks is not shown.
 */
function usableModels(
    policy: OrganizationModelPolicy,
    kind: ModelPolicyKind,
    providers: ModelPolicyProvider[]
): ModelPolicyProvider[] | 'all' {
    const enabled = policy[`enabled_${kind}_models`];
    if (enabled) {
        const enabledByProvider = new Map<string, Set<string>>();
        for (const entry of enabled) {
            const models = enabledByProvider.get(entry.provider) ?? new Set<string>();
            models.add(entry.model);
            enabledByProvider.set(entry.provider, models);
        }
        return providers
            .map((provider) => ({
                ...provider,
                models: provider.models.filter((model) => enabledByProvider.get(provider.provider)?.has(model)),
            }))
            .filter((provider) => provider.models.length > 0);
    }
    return policy[`granted_${kind}_models`] ? providers : 'all';
}

/** Read-only list of the models an organization may use, for members who cannot edit the organization. */
@Component({
    selector: 'app-allowed-models-view-dialog',
    imports: [AppSvgIconComponent, LoadingSpinnerComponent, MatTooltipModule, TabButtonComponent],
    templateUrl: './allowed-models-view-dialog.component.html',
    styleUrls: ['./allowed-models-view-dialog.component.scss'],
})
export class AllowedModelsViewDialogComponent implements OnInit {
    protected readonly policy = signal<OrganizationModelPolicy | null>(null);
    protected readonly policyFailed = signal(false);
    protected readonly activeKind = signal<ModelPolicyKind>('llm');
    private readonly providers = signal<Partial<Record<ModelPolicyKind, ProvidersLoad>>>({});
    /** Expanded groups, as `<kind>/<provider>`. */
    private readonly expanded = signal<ReadonlySet<string>>(new Set());

    protected readonly activeTab = computed(() => TABS.find((tab) => tab.kind === this.activeKind()) ?? TABS[0]);
    protected readonly view = computed<KindView>(() => {
        const policy = this.policy();
        if (this.policyFailed()) return { state: 'failed' };
        if (!policy) return { state: 'loading' };

        const kind = this.activeKind();
        if (!needsProviders(policy, kind)) return { state: 'all' };
        const load = this.providers()[kind];
        if (load === 'failed') return { state: 'failed' };
        if (load === undefined || load === 'loading') return { state: 'loading' };

        const usable = usableModels(policy, kind, load);
        if (usable === 'all') return { state: 'all' };
        const expanded = this.expanded();
        return {
            state: 'groups',
            groups: usable.map((provider) => ({
                provider: provider.provider,
                label: provider.label,
                ...getProviderHeadingIcon(provider.provider, getProviderIconPath(provider.provider)),
                listId: `allowed-models-view-${kind}-${provider.provider}`,
                expanded: expanded.has(`${kind}/${provider.provider}`),
                models: provider.models,
            })),
        };
    });

    protected readonly tabs = TABS;
    protected readonly titleId = ALLOWED_MODELS_VIEW_DIALOG_TITLE_ID;
    protected readonly data = inject<AllowedModelsViewDialogData>(DIALOG_DATA);

    private readonly dialogRef = inject(DialogRef<void>);
    private readonly organizationsApi = inject(AdminOrganizationsService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.organizationsApi
            .getModelPolicy(this.data.organizationId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (policy) => {
                    this.policy.set(policy);
                    this.loadProviders(this.activeKind());
                },
                error: () => this.policyFailed.set(true),
            });
    }

    protected selectKind(kind: ModelPolicyKind): void {
        this.activeKind.set(kind);
        this.loadProviders(kind);
    }

    protected toggleGroup(provider: string): void {
        const key = `${this.activeKind()}/${provider}`;
        this.expanded.update((expanded) => {
            const next = new Set(expanded);
            if (!next.delete(key)) next.add(key);
            return next;
        });
    }

    protected close(): void {
        this.dialogRef.close();
    }

    /** Requests the kind's providers unless they are loaded, on their way, or not needed; a failed load retries. */
    private loadProviders(kind: ModelPolicyKind): void {
        const policy = this.policy();
        const load = this.providers()[kind];
        if (!policy || !needsProviders(policy, kind) || (load !== undefined && load !== 'failed')) return;

        this.setProviders(kind, 'loading');
        this.organizationsApi
            .getModelPolicyModels(this.data.organizationId, kind, 'enabled')
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (providers) => this.setProviders(kind, providers),
                error: () => this.setProviders(kind, 'failed'),
            });
    }

    private setProviders(kind: ModelPolicyKind, load: ProvidersLoad): void {
        this.providers.update((providers) => ({ ...providers, [kind]: load }));
    }
}

/** Both lists unrestricted: every catalog model is usable, so there is no list to load. */
function needsProviders(policy: OrganizationModelPolicy, kind: ModelPolicyKind): boolean {
    return policy[`enabled_${kind}_models`] !== null || policy[`granted_${kind}_models`] !== null;
}
