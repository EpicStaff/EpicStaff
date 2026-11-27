import { AuthorshipFields } from '../authorship.model';

/**
 * `ngrok`: reached through an ngrok tunnel set up by `ngrok_config`.
 * `direct`: reached on this server's own public address (server configuration), with no tunnel and no settings.
 */
export type WebhookProviderType = 'ngrok' | 'direct';

export interface NgrokConfigInline {
    name: string;
    auth_token_secret_id: number | null;
    domain: string | null;
    region: 'us' | 'eu' | 'ap';
}

export type WebhookTriggerAuthKind = 'webhook' | 'telegram' | 'twilio';

export interface WebhookTriggerAuth {
    kind: WebhookTriggerAuthKind;
    secret_tail: string | null;
    /** Id of the secret in use (`null` when none is set); its name comes from the secrets list. */
    secret_id: number | null;
}

// Also built client-side as the form value of webhook-trigger-field, so the read-only
// author, creation time and last-edit fields are optional.
export interface WebhookTriggerModel extends Partial<AuthorshipFields> {
    id?: number;
    path: string;
    provider_type: WebhookProviderType | null;
    /** Set only for an ngrok trigger. */
    ngrok_config: NgrokConfigInline | null;
    /**
     * Where requests reach the trigger (`<base>/webhooks/<public id>/<path>`); a direct trigger has it at once, an
     * ngrok one once its tunnel is up. Null while no base URL is known.
     */
    live_url?: string | null;
    /** Read-only id that makes the trigger's URL unique; shown only inside `live_url`, never on its own. */
    public_id?: string;
    /**
     * Read-only. The URL from before triggers had their own id (`<base>/webhooks/<path>`), while it still answers;
     * null once stopped (by the user, or by a path rename) and for triggers created since.
     */
    legacy_url?: string | null;
    /** Read-only: whether the old URL is still served. */
    legacy_path_route?: boolean;
    auth_kind?: WebhookTriggerAuthKind;
    auth_secret_id?: number | null;
    auth?: WebhookTriggerAuth | null;
    /** Read-only ISO 8601 creation time; null for triggers created before it was recorded. */
    created_at?: string | null;
    /**
     * Read-only, only on the answer to a write (stopping the old URL, or changing the path or the auth secret):
     * the change was saved, but registering the trigger's Telegram bot at its URL again failed and has to be
     * retried. Absent when there was nothing to register or registering worked.
     */
    telegram_registration_warning?: string;
}

/** How a trigger is named on screen: an ngrok trigger by its tunnel name, any other (or one without a name) by its path. */
export function webhookTriggerName(trigger: WebhookTriggerModel): string {
    const ngrokName = trigger.provider_type === 'ngrok' ? trigger.ngrok_config?.name : null;
    return ngrokName || trigger.path || '';
}

export interface WebhookTriggerFlowReference {
    id: number;
    name: string;
}

// `GET /webhook-triggers/{id}/flows/`: the flows whose trigger nodes use the trigger. `flow_count` is the
// true number of them; `flows` lists up to 50 by name and is empty when the caller cannot read flows.
export interface WebhookTriggerFlowsResponse {
    flow_count: number;
    flows: WebhookTriggerFlowReference[];
}

// Body of `POST`/`PATCH /webhook-triggers/`: only the writable fields. The read-only ones
// (`id`, `live_url`, `public_id`, `legacy_url`, `legacy_path_route`, `auth`, the author, the creation time, the
// last edit, `telegram_registration_warning`) are never sent back.
// `ngrok_config` is sent only for an ngrok trigger: the backend refuses it on a direct one.
export type WebhookTriggerPayload = Pick<
    WebhookTriggerModel,
    'path' | 'provider_type' | 'auth_kind' | 'auth_secret_id'
> &
    Partial<Pick<WebhookTriggerModel, 'ngrok_config'>>;

// Form value of webhook-trigger-field: an existing trigger's PK or a trigger being edited.
// Node serializers accept only the PK; new triggers are created via WebhookTriggerService.
export type WebhookTriggerWrite = number | WebhookTriggerModel;

/** A webhook trigger in the recycle bin, as its bin list names it (`name` is the trigger's path). */
export interface BinnedWebhookTrigger {
    id: number;
    name: string;
}
