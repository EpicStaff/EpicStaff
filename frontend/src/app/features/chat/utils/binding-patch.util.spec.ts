import { CHAT_BINDING_DEFAULTS, ChatBinding, ChatBindingInput } from '../models/chat.model';
import { bindingPatch } from './binding-patch.util';

const original: ChatBinding = {
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Support',
    bot_display_name: 'Support',
    public_key: 'pk',
    is_active: true,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
    delivery_url: '',
    messages_endpoint: 'http://localhost/chat/server/v1/bindings/b-1/messages',
    bot_api_enabled: false,
    bot_source_mode: 'any',
    bot_allowed_source_cidrs: [],
    delivery_failing_since: null,
    delivery_last_error: '',
    telegram: null,
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    allowed_origins: ['https://a.example'],
    token_budget_per_conversation: 5000,
    daily_token_budget: 1_000_000,
};

const values = (overrides: Partial<ChatBindingInput>): ChatBindingInput => ({
    name: original.name,
    bot_display_name: original.bot_display_name,
    graph_id: original.graph_id,
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    allowed_origins: ['https://a.example'],
    token_budget_per_conversation: 5000,
    daily_token_budget: 1_000_000,
    delivery_url: '',
    bot_source_mode: 'any',
    bot_allowed_source_cidrs: [],
    ...overrides,
});

describe('bindingPatch', () => {
    it('sends only the changed keys, nothing when equal arrays and values are unchanged', () => {
        expect(bindingPatch(original, values({}))).toEqual({});
        expect(
            bindingPatch(
                original,
                values({
                    name: 'Sales',
                    token_budget_per_conversation: 8000,
                    allowed_origins: [],
                    delivery_url: 'https://bot.example.com/hook',
                })
            )
        ).toEqual({
            name: 'Sales',
            token_budget_per_conversation: 8000,
            allowed_origins: [],
            delivery_url: 'https://bot.example.com/hook',
        });
    });

    // The server stores the senders normalized and checks the list against the mode, so the pair goes together.
    it.each<{ stored: string[]; edited: string[]; patch: object }>([
        { stored: ['10.0.0.1/32'], edited: ['10.0.0.1'], patch: {} },
        { stored: ['2001:db8::1/128', '10.0.0.0/8'], edited: ['2001:DB8::1', '10.0.0.0/8'], patch: {} },
        {
            stored: ['10.0.0.1/32'],
            edited: ['10.0.0.1', '203.0.113.0/24'],
            patch: { bot_source_mode: 'list', bot_allowed_source_cidrs: ['10.0.0.1', '203.0.113.0/24'] },
        },
        {
            stored: ['10.0.0.0/8'],
            edited: ['10.0.0.0'],
            patch: { bot_source_mode: 'list', bot_allowed_source_cidrs: ['10.0.0.0'] },
        },
    ])('sends the allowed senders $edited over stored $stored as $patch', ({ stored, edited, patch }) => {
        const listed: ChatBinding = { ...original, bot_source_mode: 'list', bot_allowed_source_cidrs: stored };
        expect(bindingPatch(listed, values({ bot_source_mode: 'list', bot_allowed_source_cidrs: edited }))).toEqual(
            patch
        );
    });

    it('sends the sender list with a changed mode, even when the list itself is unchanged', () => {
        expect(bindingPatch(original, values({ bot_source_mode: 'list' }))).toEqual({
            bot_source_mode: 'list',
            bot_allowed_source_cidrs: [],
        });
    });
});
