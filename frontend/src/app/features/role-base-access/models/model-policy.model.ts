import { UserSummary } from '@shared/models';

/** A catalog model: the catalog's provider name and model name. */
export interface ModelPolicyEntry {
    provider: string;
    model: string;
}

/** `decision` is the catalog's name for decision models. */
export type ModelPolicyKind = 'llm' | 'embedding' | 'decision';

/**
 * GET / PATCH /api/admin/organizations/{id}/model-policy/.
 * A list of null means every model of that kind; an empty list means none.
 */
export interface OrganizationModelPolicy {
    enabled_llm_models: ModelPolicyEntry[] | null;
    enabled_embedding_models: ModelPolicyEntry[] | null;
    enabled_decision_models: ModelPolicyEntry[] | null;
    custom_models_allowed: boolean;
    /** Whether a decision model configuration may answer with an LLM configuration. */
    decision_llm_allowed: boolean;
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
