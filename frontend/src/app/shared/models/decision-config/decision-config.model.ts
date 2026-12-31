import { AuthorshipFields } from '../authorship.model';

export interface DecisionConfig extends AuthorshipFields {
    id: number;
    custom_name: string;
    /** A catalog provider, or `llm` for a linked LLM config; empty when an import did not know it. */
    provider: string;
    /** Null for the `llm` provider, and when an import did not know the model. */
    model_name: string | null;
    api_key_secret_id: number | null;
    /** The names of the items the fields reference; a secret the reader can't see has a null id and a name here. */
    reference_names?: { api_key_secret_id?: string | null };
    /** The LLM config answering the questions; set for the `llm` provider only. */
    llm_config: number | null;
    /** The provider's connection fields, e.g. `base_url`. */
    connection: Record<string, unknown>;
    /** Read-only: the config is broken or outdated. */
    needs_review: boolean;
    /** Read-only: why `needs_review` is set. */
    review_reasons: string[];
    /** Read-only: the organization's limit allows the config's model, or the `llm` provider. */
    model_allowed: boolean;
    created_at: string;
}

export type DecisionConfigWrite = Pick<
    DecisionConfig,
    'custom_name' | 'provider' | 'model_name' | 'api_key_secret_id' | 'llm_config'
> &
    Partial<Pick<DecisionConfig, 'connection'>>;

export type CdtPromptKind = 'llm' | 'decision';

export interface NoulQuestion {
    type: 'noul';
    instructions: string;
    criteria?: { true?: string; false?: string } | null;
}

export interface ChoiceQuestion {
    type: 'choice';
    instructions: string;
    criteria: Record<string, string>;
}

export interface ScoreQuestion {
    type: 'score';
    instructions: string;
    /** Levels from low to high; the index is the score. */
    criteria: string[];
}

export type DecisionQuestion = NoulQuestion | ChoiceQuestion | ScoreQuestion;
