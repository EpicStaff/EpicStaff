import { UserSummary } from '@shared/models';

/** A catalog model: the catalog's provider name and model name. */
export interface ModelPolicyEntry {
    provider: string;
    model: string;
}

export type ModelPolicyKind = 'llm' | 'embedding';

/**
 * GET / PATCH /api/admin/organizations/{id}/model-policy/.
 * A list of null means every model of that kind; an empty list means none.
 */
export interface OrganizationModelPolicy {
    enabled_llm_models: ModelPolicyEntry[] | null;
    enabled_embedding_models: ModelPolicyEntry[] | null;
    custom_models_allowed: boolean;
    /** How many catalog models of each kind exist. */
    catalog_counts: Record<ModelPolicyKind, number>;
    /** Null while the organization has never changed its policy. */
    updated_at: string | null;
    updated_by: UserSummary | null;
}

/** GET .../model-policy/models/?kind=: one catalog provider and the model names it offers. */
export interface ModelPolicyProvider {
    provider: string;
    label: string;
    models: string[];
}
