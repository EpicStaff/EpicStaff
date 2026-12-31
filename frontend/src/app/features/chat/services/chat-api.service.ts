import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { SKIP_AUTH_HEADER_OVERRIDE } from '../../../core/interceptors/skip-auth-header-override.context';
import { SKIP_FORBIDDEN_RELOAD } from '../../../core/interceptors/skip-forbidden-reload.context';
import { ConfigService } from '../../../services/config';
import {
    ChatBinding,
    ChatBindingInput,
    ChatBindingLimits,
    ChatBindingPatch,
    ChatBindingWithSecret,
    ChatBotKey,
    ChatContractCheck,
    ChatConversation,
    ChatConversationPage,
    ChatInboxBadges,
    ChatInboxOrder,
    ChatInboxSection,
    ChatMyAlias,
    ChatMyAliasResult,
    ChatOperatorMessage,
    ChatSendResult,
    ChatSnippet,
    ChatTelegramConnectInput,
    ChatTelegramWebhookStatus,
    ChatTestConversation,
    ChatTicket,
    ChatVisitorMessageExtras,
} from '../models/chat.model';

export const CHAT_MESSAGES_PAGE_SIZE = 50;

export interface ConversationListParams {
    section: ChatInboxSection;
    binding: string | null;
    cursor?: string | null;
    // Only the conversations the caller holds; the server lists none in Bot.
    mine?: boolean;
    // In progress, Bot and Bot Testing; Waiting is always longest wait first, Closed most recently closed first.
    order?: ChatInboxOrder;
    // Visitor number, a signed visitor's id prefix or the holder's name; a blank one is not sent.
    q?: string | null;
}

/** HTTP only (no state). Operator routes get the JWT and org header from the app interceptors;
 *  public routes are called as the widget would, with the conversation's visitor token. */
@Injectable({ providedIn: 'root' })
export class ChatApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get operatorUrl(): string {
        return `${this.configService.chatApiUrl}operator/v1/`;
    }

    private get publicUrl(): string {
        return `${this.configService.chatApiUrl}public/v1/`;
    }

    // ---- bindings ----

    getBindings(): Observable<ChatBinding[]> {
        return this.http.get<ChatBinding[]>(`${this.operatorUrl}bindings`);
    }

    getBindingLimits(): Observable<ChatBindingLimits> {
        return this.http.get<ChatBindingLimits>(`${this.operatorUrl}bindings/limits`);
    }

    /** 400 `unknown_flow` when the flow does not exist in the org. */
    checkContract(graphId: number): Observable<ChatContractCheck> {
        return this.http.get<ChatContractCheck>(`${this.operatorUrl}bindings/contract`, {
            params: new HttpParams().set('graph_id', graphId),
        });
    }

    /** A save whose flow fails the contract still succeeds: it returns the binding paused, with its errors. */
    createBinding(body: ChatBindingInput): Observable<ChatBindingWithSecret> {
        return this.http.post<ChatBindingWithSecret>(`${this.operatorUrl}bindings`, body);
    }

    /** `identity_secret` is present only when the patch switched `identity_mode` to `signed`. */
    updateBinding(id: string, patch: ChatBindingPatch): Observable<ChatBinding | ChatBindingWithSecret> {
        return this.http.patch<ChatBinding | ChatBindingWithSecret>(`${this.operatorUrl}bindings/${id}`, patch);
    }

    pauseBinding(id: string): Observable<ChatBinding> {
        return this.http.post<ChatBinding>(`${this.operatorUrl}bindings/${id}/pause`, {});
    }

    /** Re-checks the contract: 400 `contract_failed` or `unknown_flow` leaves the binding paused. */
    resumeBinding(id: string): Observable<ChatBinding> {
        return this.http.post<ChatBinding>(`${this.operatorUrl}bindings/${id}/resume`, {});
    }

    deleteBinding(id: string): Observable<void> {
        return this.http.delete<void>(`${this.operatorUrl}bindings/${id}`);
    }

    rotateKey(id: string): Observable<ChatBinding> {
        return this.http.post<ChatBinding>(`${this.operatorUrl}bindings/${id}/rotate-key`, {});
    }

    /** Creates the desk's bot key, or replaces it: the old one stops working at once. Only this answer holds the key. */
    createBotKey(id: string): Observable<ChatBotKey> {
        return this.http.post<ChatBotKey>(`${this.operatorUrl}bindings/${id}/bot-key`, {});
    }

    /** Turns the bot API off: the bot's calls are refused, and pushes not yet delivered are dropped. */
    deleteBotKey(id: string): Observable<void> {
        return this.http.delete<void>(`${this.operatorUrl}bindings/${id}/bot-key`);
    }

    /**
     * Connects the desk to a Telegram bot, with the token a secret holds, and answers the desk. 409
     * `telegram_webhook_conflict` (with `context.current_url`) while the bot sends its updates elsewhere and
     * `replace_webhook` is false; 409 `bot_api_enabled`, `telegram_bot_in_use`, `telegram_needs_https`; 400
     * `validation_error` on `secret_id` (the secret holds no bot token), `unknown_secret`, `telegram_token_rejected`;
     * 403 `secret_use_forbidden`; 502 `telegram_unavailable`; 503 `upstream_unavailable` (the secret could not be read).
     */
    connectTelegram(id: string, body: ChatTelegramConnectInput): Observable<ChatBinding> {
        return this.http.post<ChatBinding>(`${this.operatorUrl}bindings/${id}/telegram`, body);
    }

    /** Disconnects the desk's Telegram bot: pushes not yet delivered are dropped. 204 also when none is connected. */
    disconnectTelegram(id: string): Observable<void> {
        return this.http.delete<void>(`${this.operatorUrl}bindings/${id}/telegram`);
    }

    /**
     * Reads from Telegram where the connected bot sends its updates. 409 `telegram_not_connected`; 400
     * `telegram_token_rejected`; 502 `telegram_unavailable`.
     */
    getTelegramWebhook(id: string): Observable<ChatTelegramWebhookStatus> {
        return this.http.get<ChatTelegramWebhookStatus>(`${this.operatorUrl}bindings/${id}/telegram/webhook`);
    }

    /**
     * Points the connected bot's webhook at this desk again, with the stored token, replacing whatever address it has
     * now; answers the desk. 409 `telegram_change_in_progress`, `telegram_not_connected`; 400 `telegram_token_rejected`;
     * 502 `telegram_unavailable`.
     */
    reconnectTelegramWebhook(id: string): Observable<ChatBinding> {
        return this.http.post<ChatBinding>(`${this.operatorUrl}bindings/${id}/telegram/webhook`, {});
    }

    getSnippet(id: string): Observable<ChatSnippet> {
        return this.http.get<ChatSnippet>(`${this.operatorUrl}bindings/${id}/snippet`);
    }

    /** The caller's aliases on the active org's desks; a desk without one is absent. */
    getMyAliases(): Observable<ChatMyAlias[]> {
        return this.http.get<ChatMyAlias[]>(`${this.operatorUrl}bindings/my-aliases`);
    }

    /**
     * Sets the caller's alias on a desk; null (or blank) clears it. 409 `alias_taken` (another operator on the desk
     * uses it) or `alias_reserved` (the desk's bot name); 400 `validation_error` with `errors[]`.
     */
    setMyAlias(bindingId: string, alias: string | null): Observable<ChatMyAliasResult> {
        return this.http.put<ChatMyAliasResult>(`${this.operatorUrl}bindings/${bindingId}/my-alias`, { alias });
    }

    createTestConversation(bindingId: string): Observable<ChatTestConversation> {
        return this.http.post<ChatTestConversation>(`${this.operatorUrl}bindings/${bindingId}/test-conversation`, {});
    }

    /** A fresh visitor token for an existing test conversation (400 `not_a_test_conversation` otherwise). */
    issueVisitorToken(conversationId: string): Observable<{ visitor_token: string }> {
        return this.http.post<{ visitor_token: string }>(
            `${this.operatorUrl}conversations/${conversationId}/visitor-token`,
            {}
        );
    }

    // ---- inbox ----

    getInboxTicket(): Observable<ChatTicket> {
        return this.http.post<ChatTicket>(`${this.operatorUrl}inbox/stream-ticket`, {}, this.inBackground());
    }

    inboxStreamUrl(ticket: string): string {
        return `${this.operatorUrl}inbox/stream?ticket=${encodeURIComponent(ticket)}`;
    }

    getConversations(params: ConversationListParams): Observable<ChatConversationPage> {
        let httpParams = new HttpParams().set('section', params.section);
        if (params.cursor) httpParams = httpParams.set('cursor', params.cursor);
        if (params.binding) httpParams = httpParams.set('binding', params.binding);
        if (params.mine) httpParams = httpParams.set('mine', true);
        if (params.order) httpParams = httpParams.set('order', params.order);
        const search = params.q?.trim();
        if (search) httpParams = httpParams.set('q', search);
        return this.http.get<ChatConversationPage>(`${this.operatorUrl}conversations`, { params: httpParams });
    }

    /**
     * One conversation, closed or open: what a link to one beyond the listed pages opens. 404 for an unknown id and for
     * another org's.
     */
    getConversation(conversationId: string): Observable<ChatConversation> {
        return this.http.get<ChatConversation>(`${this.operatorUrl}conversations/${conversationId}`);
    }

    /** Every conversation waiting for a person, org-wide; the inbox stream keeps the set current. */
    getInboxBadges(): Observable<ChatInboxBadges> {
        return this.http.get<ChatInboxBadges>(`${this.operatorUrl}inbox/badges`, this.inBackground());
    }

    /** Newest page, oldest first; `before` pages backward from a message id. */
    getMessages(conversationId: string, before: string | null = null): Observable<ChatOperatorMessage[]> {
        let httpParams = new HttpParams().set('limit', CHAT_MESSAGES_PAGE_SIZE);
        if (before) httpParams = httpParams.set('before', before);
        return this.http.get<ChatOperatorMessage[]>(`${this.operatorUrl}conversations/${conversationId}/messages`, {
            params: httpParams,
        });
    }

    claim(conversationId: string, force = false): Observable<ChatConversation> {
        return this.http.post<ChatConversation>(`${this.operatorUrl}conversations/${conversationId}/claim`, { force });
    }

    release(conversationId: string): Observable<ChatConversation> {
        return this.http.post<ChatConversation>(`${this.operatorUrl}conversations/${conversationId}/release`, {});
    }

    /**
     * Closes a conversation for good, as resolved (the UI says Resolve or Close conversation by the desk's style).
     * Idempotent; 409 `claimed_by_other` while another operator holds it, unless `force`.
     */
    close(conversationId: string, force = false): Observable<ChatConversation> {
        return this.http.post<ChatConversation>(`${this.operatorUrl}conversations/${conversationId}/close`, { force });
    }

    reply(conversationId: string, content: string): Observable<ChatOperatorMessage> {
        return this.http.post<ChatOperatorMessage>(`${this.operatorUrl}conversations/${conversationId}/messages`, {
            content,
        });
    }

    // ---- public widget contract, used by the simulate panel ----

    sendAsVisitor(
        conversationId: string,
        visitorToken: string,
        content: string,
        extras: ChatVisitorMessageExtras = {}
    ): Observable<ChatSendResult> {
        const body: ChatVisitorMessageExtras & { content: string } = { content };
        if (extras.action) body.action = extras.action;
        if (extras.chat_extra_data) body.chat_extra_data = extras.chat_extra_data;
        return this.http.post<ChatSendResult>(
            `${this.publicUrl}conversations/${conversationId}/messages`,
            body,
            this.asVisitor(visitorToken)
        );
    }

    /** For the inbox stream's own calls, which run on every page: a chat service 403 must not remount the route. */
    private inBackground(): { context: HttpContext } {
        return { context: new HttpContext().set(SKIP_FORBIDDEN_RELOAD, true) };
    }

    /** The visitor token replaces the user JWT, and a public 401/403 is the widget's problem, not a session problem. */
    private asVisitor(visitorToken: string): { headers: Record<string, string>; context: HttpContext } {
        return {
            headers: { Authorization: `Bearer ${visitorToken}` },
            context: new HttpContext().set(SKIP_AUTH_HEADER_OVERRIDE, true).set(SKIP_FORBIDDEN_RELOAD, true),
        };
    }
}
