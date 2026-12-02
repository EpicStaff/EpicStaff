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

/**
 * Who may send to a trigger. `any`: anyone (the secret is the only check). `list`: only the addresses in
 * `allowed_source_cidrs`; any other sender gets a 403 before the secret is checked, and the secret is still required.
 */
export type WebhookSourceMode = 'any' | 'list';

/**
 * Whether the value is one of the modes the app writes. Anything else is never sent back: the app does not know what
 * it allows, so writing over it could let more senders in.
 */
export function isWebhookSourceMode(value: unknown): value is WebhookSourceMode {
    return value === 'any' || value === 'list';
}

/** Entry of `allowed_source_cidrs` that stands for Telegram's published webhook ranges. */
export const TELEGRAM_SOURCE_PRESET = 'preset:telegram';

/** The most distinct entries `allowed_source_cidrs` keeps, a preset counting as one; repeats are merged. */
export const ALLOWED_SOURCE_ENTRIES_MAX = 50;

/** The most entries one request may send in `allowed_source_cidrs`, repeats included. */
export const ALLOWED_SOURCE_ROWS_MAX = 200;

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
    /** Who may send to the trigger. Left out of a write, the stored setting is kept. */
    source_mode?: WebhookSourceMode;
    /**
     * The senders of a `list` trigger, empty otherwise. Read back in stored form: a single address as `/32` (IPv4) or
     * `/128` (IPv6), a range as its network, a preset as `preset:<name>` (`TELEGRAM_SOURCE_PRESET`).
     */
    allowed_source_cidrs?: string[];
    /**
     * Online (`true`) or offline. While offline its URLs answer 404, no flow starts, and the calls of a Twilio
     * channel on it are refused. An ngrok trigger's tunnel is closed (`live_url` and `legacy_url` are then null). A
     * direct trigger keeps its `live_url`, so only this field tells it is offline.
     */
    is_enabled: boolean;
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

/** Whether the trigger is switched off. */
export function isWebhookTriggerOffline(trigger: Pick<WebhookTriggerModel, 'is_enabled'>): boolean {
    return !trigger.is_enabled;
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
// `source_mode` and `allowed_source_cidrs` go together: on an update the backend keeps omitted entries only while the
// mode stays the same, and refuses entries with `any`, which sends an empty list.
// `is_enabled` is sent only when the draft carries it (`WebhookTriggerDraft`); left out, the stored state is kept.
export type WebhookTriggerPayload = Pick<
    WebhookTriggerModel,
    'path' | 'provider_type' | 'auth_kind' | 'auth_secret_id'
> &
    Partial<Pick<WebhookTriggerModel, 'ngrok_config' | 'is_enabled'>> &
    Partial<WebhookTriggerSourcePayload>;

export interface WebhookTriggerSourcePayload {
    source_mode: WebhookSourceMode;
    allowed_source_cidrs: string[];
}

/**
 * A trigger as the app builds it to create or update one. `is_enabled` is set only where the user chose a state (the
 * Online switch): a draft without it leaves the stored state as it is, and a new trigger then starts online.
 */
export type WebhookTriggerDraft = Omit<WebhookTriggerModel, 'is_enabled'> &
    Partial<Pick<WebhookTriggerModel, 'is_enabled'>>;

// Form value of webhook-trigger-field: an existing trigger's PK or a trigger being written.
// Node serializers accept only the PK; new triggers are created via WebhookTriggerService.
export type WebhookTriggerWrite = number | WebhookTriggerDraft;

/** A webhook trigger in the recycle bin, as its bin list names it (`name` is the trigger's path). */
export interface BinnedWebhookTrigger {
    id: number;
    name: string;
}
