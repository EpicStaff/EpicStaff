import { ComponentFixture, TestBed } from '@angular/core/testing';

import { CHAT_BINDING_DEFAULTS, ChatBinding } from '../../models/chat.model';
import { DeskRunState, DeskStatusSelectComponent } from './desk-status-select.component';

const binding = (overrides: Partial<ChatBinding>): ChatBinding => ({
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Sales',
    bot_display_name: 'Sales',
    public_key: 'pk',
    is_active: true,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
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
    ...overrides,
});

describe('DeskStatusSelectComponent', () => {
    let fixture: ComponentFixture<DeskStatusSelectComponent>;
    let picked: DeskRunState[];

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const trigger = (): HTMLButtonElement | null => host().querySelector('button.desk-status');
    const menuItems = (): HTMLButtonElement[] =>
        Array.from(document.querySelectorAll<HTMLButtonElement>('.desk-status-menu__item'));

    function render(desk: ChatBinding, canChange: boolean): void {
        fixture = TestBed.createComponent(DeskStatusSelectComponent);
        fixture.componentRef.setInput('binding', desk);
        fixture.componentRef.setInput('canChange', canChange);
        picked = [];
        fixture.componentInstance.runStateChange.subscribe((state) => picked.push(state));
        fixture.detectChanges();
    }

    function openMenu(): void {
        trigger()!.click();
        fixture.detectChanges();
    }

    afterEach(() => fixture?.destroy());

    it('lets only a user with the right change the state, and asks for it only when it differs', () => {
        render(binding({}), false);
        expect(trigger()).toBeNull();

        render(binding({}), true);
        openMenu();
        menuItems()[0].click();
        expect(picked).toEqual([]);

        openMenu();
        menuItems()[1].click();
        expect(picked).toEqual(['paused']);
    });
});
