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
    ...overrides,
});

describe('bindingPatch', () => {
    it('sends only the changed keys, nothing when equal arrays and values are unchanged', () => {
        expect(bindingPatch(original, values({}))).toEqual({});
        expect(
            bindingPatch(original, values({ name: 'Sales', token_budget_per_conversation: 8000, allowed_origins: [] }))
        ).toEqual({
            name: 'Sales',
            token_budget_per_conversation: 8000,
            allowed_origins: [],
        });
    });
});
