import { ModelPolicyEntry, ModelPolicyProvider } from '../../models/model-policy.model';

export type ProviderSelectionState = 'all' | 'some' | 'none';

/**
 * The models ticked in one list (one tier, one kind) while it is edited. Ticks are kept while restriction is off, so
 * turning it back on restores them; the stored value is then null. A stored entry the providers do not offer is
 * dropped. Mutable: the editor bumps a signal after each change.
 */
export class AllowedModelsSelection {
    /** False: every model is allowed ("All models"), stored as null. */
    restricted: boolean;
    /** How many models the providers offer. */
    readonly total: number;

    private readonly providers: ModelPolicyProvider[];
    private readonly offeredByProvider = new Map<string, Set<string>>();
    private readonly selectedByProvider = new Map<string, Set<string>>();

    constructor(providers: ModelPolicyProvider[], selected: ModelPolicyEntry[] | null) {
        this.providers = providers;
        this.total = providers.reduce((sum, provider) => sum + provider.models.length, 0);
        this.restricted = selected !== null;
        for (const provider of providers) {
            this.offeredByProvider.set(provider.provider, new Set(provider.models));
            this.selectedByProvider.set(provider.provider, new Set());
        }
        this.selectEntries(selected ?? []);
    }

    /** How many models are ticked across all providers. */
    get selectedCount(): number {
        let count = 0;
        for (const models of this.selectedByProvider.values()) count += models.size;
        return count;
    }

    isSelected(provider: string, model: string): boolean {
        return this.selectedByProvider.get(provider)?.has(model) ?? false;
    }

    providerState(provider: string): ProviderSelectionState {
        const count = this.providerCount(provider);
        if (count === 0) return 'none';
        return count === this.offeredByProvider.get(provider)!.size ? 'all' : 'some';
    }

    providerCount(provider: string): number {
        return this.selectedByProvider.get(provider)?.size ?? 0;
    }

    toggleModel(provider: string, model: string): void {
        const selected = this.selectedByProvider.get(provider);
        if (!selected || !this.offers(provider, model)) return;
        if (!selected.delete(model)) selected.add(model);
    }

    /** A fully ticked provider is cleared; any other gets all its models ticked. */
    toggleProvider(provider: string): void {
        if (!this.selectedByProvider.has(provider)) return;
        const offered = this.offeredByProvider.get(provider)!;
        this.selectedByProvider.set(provider, new Set(this.providerState(provider) === 'all' ? [] : offered));
    }

    /** Ticks each entry the providers offer; the others are skipped. */
    selectEntries(entries: ModelPolicyEntry[]): void {
        for (const entry of entries) {
            if (this.offers(entry.provider, entry.model)) {
                this.selectedByProvider.get(entry.provider)!.add(entry.model);
            }
        }
    }

    setRestricted(value: boolean): void {
        this.restricted = value;
    }

    /** A copy the later changes to this selection do not reach. */
    copy(): AllowedModelsSelection {
        const copy = new AllowedModelsSelection(this.providers, null);
        copy.restricted = this.restricted;
        for (const [provider, models] of this.selectedByProvider) {
            copy.selectedByProvider.set(provider, new Set(models));
        }
        return copy;
    }

    /** In the providers' order. */
    toValue(): ModelPolicyEntry[] | null {
        if (!this.restricted) return null;
        return this.providers.flatMap((provider) =>
            provider.models
                .filter((model) => this.isSelected(provider.provider, model))
                .map((model) => ({ provider: provider.provider, model }))
        );
    }

    private offers(provider: string, model: string): boolean {
        return this.offeredByProvider.get(provider)?.has(model) ?? false;
    }
}
