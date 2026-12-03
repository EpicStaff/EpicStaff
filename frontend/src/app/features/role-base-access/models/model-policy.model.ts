import { UserSummary } from '@shared/models';

/** A catalog model: the catalog's provider name and model name. */
export interface ModelPolicyEntry {
    provider: string;
    model: string;
}

export type ModelPolicyKind = 'llm' | 'embedding';

/** `granted`: set by a superadmin. `enabled`: chosen by the organization from the granted models. */
export type ModelPolicyTier = 'granted' | 'enabled';

/**
 * GET / PATCH /api/admin/organizations/{id}/model-policy/.
 * A list of null means every model of that kind; an empty list means none.
 */
export interface OrganizationModelPolicy {
    granted_llm_models: ModelPolicyEntry[] | null;
    granted_embedding_models: ModelPolicyEntry[] | null;
    enabled_llm_models: ModelPolicyEntry[] | null;
    enabled_embedding_models: ModelPolicyEntry[] | null;
    custom_models_allowed: boolean;
    /** How many catalog models of each kind exist. */
    catalog_counts: Record<ModelPolicyKind, number>;
    /** Null while the organization has never changed its policy. */
    updated_at: string | null;
    updated_by: UserSummary | null;
    /** PATCH only: how many entries the save removed from the enabled models. */
    pruned?: Record<ModelPolicyKind, number>;
}

/** GET .../model-policy/models/?kind=&tier=: one provider and the model names it offers at that tier. */
export interface ModelPolicyProvider {
    provider: string;
    label: string;
    models: string[];
}
