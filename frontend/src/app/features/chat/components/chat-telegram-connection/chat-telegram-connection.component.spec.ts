import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { of, Subject, throwError } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { CHAT_BINDING_DEFAULTS, ChatBinding } from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatTelegramConnectionComponent } from './chat-telegram-connection.component';

// app-button's collapse-on-overflow directive observes its size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const TOKEN = '111:AAH9f8Kq2c7XvYbN4pLmR1sT6uW0zEjDdQo';
const OTHER_HOOK = 'https://other.example.com/hook';
const CONNECTION = {
    bot_username: 'desk_bot',
    webhook_url: 'https://chat.example.com/chat/telegram/v1/bindings/b-1/updates',
    connected_at: '2026-12-22T10:00:00+00:00',
};

const binding = (overrides: Partial<ChatBinding> = {}): ChatBinding => ({
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Support',
    bot_display_name: 'Support',
    public_key: 'pk-1',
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
    token_budget_per_conversation: 200_000,
    daily_token_budget: 1_000_000,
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

/** The chat service's error answer: one item with `code`, `attr` and `context`. */
const refusalError = (status: number, code: string, attr: string | null = null, context: object | null = null) =>
    new HttpErrorResponse({
        status,
        error: {
            type: status < 500 ? 'client_error' : 'server_error',
            errors: [{ code, detail: code, attr, context }],
        },
    });

const refusal = (status: number, code: string, attr: string | null = null, context: object | null = null) =>
    throwError(() => refusalError(status, code, attr, context));

describe('ChatTelegramConnectionComponent', () => {
    let fixture: ComponentFixture<ChatTelegramConnectionComponent>;
    const chatApi = { connectTelegram: vi.fn(), disconnectTelegram: vi.fn() };
    const confirmation = { confirm: vi.fn(), confirmDelete: vi.fn() };
    const toast = { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() };

    /** Renders the tab; like the settings dialog, it takes back each desk the tab emits. */
    function render(desk: ChatBinding, canUpdate = true): void {
        fixture = TestBed.createComponent(ChatTelegramConnectionComponent);
        fixture.componentRef.setInput('binding', desk);
        fixture.componentRef.setInput('canUpdate', canUpdate);
        fixture.componentInstance.bindingChange.subscribe((updated) =>
            fixture.componentRef.setInput('binding', updated)
        );
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function shown(): string {
        return host().textContent?.replace(/\s+/g, ' ') ?? '';
    }

    /** The field labelled "Bot token", found as a screen reader finds it. */
    function tokenField(): HTMLInputElement | null {
        const label = Array.from(host().querySelectorAll('label')).find(
            (candidate) => candidate.textContent?.trim() === 'Bot token'
        );
        return label ? (host().ownerDocument.getElementById(label.htmlFor) as HTMLInputElement | null) : null;
    }

    /** The live region screen readers read a refusal or a conflict from. */
    function alerts(): HTMLElement[] {
        return Array.from(host().querySelectorAll<HTMLElement>('[role="alert"]'));
    }

    function announced(): string {
        const [region] = alerts();
        return region.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    /** The warning callouts shown, as their text. */
    function warnings(): string[] {
        return Array.from(host().querySelectorAll('app-hint-message')).map(
            (callout) => callout.textContent?.replace(/\s+/g, ' ').trim() ?? ''
        );
    }

    /** The ids the token field is described by. */
    function describedBy(): string[] {
        return (tokenField()?.getAttribute('aria-describedby') ?? '').split(/\s+/).filter(Boolean);
    }

    function button(label: string): HTMLButtonElement | undefined {
        return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => candidate.textContent?.trim() === label
        );
    }

    function click(label: string): void {
        const target = button(label);
        if (!target) throw new Error(`No ${label} button`);
        target.click();
        fixture.detectChanges();
    }

    function typeToken(value: string): void {
        const field = tokenField();
        if (!field) throw new Error('No bot token field');
        field.value = value;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        TestBed.configureTestingModule({
            imports: [ChatTelegramConnectionComponent],
            providers: [
                { provide: ChatApiService, useValue: chatApi },
                { provide: ConfirmationDialogService, useValue: confirmation },
                { provide: ToastService, useValue: toast },
            ],
        });
    });

    it('connects with the typed token, not replacing another webhook', () => {
        chatApi.connectTelegram.mockReturnValue(of(binding({ telegram: CONNECTION })));
        render(binding());
        typeToken(TOKEN);
        click('Connect');
        expect(chatApi.connectTelegram).toHaveBeenCalledExactlyOnceWith('b-1', {
            bot_token: TOKEN,
            replace_webhook: false,
        });
    });

    it('shows where the bot sends its updates now and replaces that only when the user asks', () => {
        chatApi.connectTelegram.mockReturnValueOnce(
            refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
        );
        chatApi.connectTelegram.mockReturnValue(of(binding({ telegram: CONNECTION })));
        render(binding());
        typeToken(TOKEN);
        click('Connect');
        expect(shown()).toContain(OTHER_HOOK);

        click('Replace');
        expect(chatApi.connectTelegram).toHaveBeenCalledTimes(2);
        expect(chatApi.connectTelegram).toHaveBeenLastCalledWith('b-1', { bot_token: TOKEN, replace_webhook: true });
    });

    it('sends nothing more when the user cancels the replace', () => {
        chatApi.connectTelegram.mockReturnValue(
            refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
        );
        render(binding());
        typeToken(TOKEN);
        click('Connect');
        click('Cancel');
        expect(chatApi.connectTelegram).toHaveBeenCalledTimes(1);
        expect(shown()).not.toContain(OTHER_HOOK);
        expect(button('Replace')).toBeUndefined();
    });

    it('says why a token Telegram refused was not connected, and keeps the field', () => {
        chatApi.connectTelegram.mockReturnValue(refusal(400, 'telegram_token_rejected', 'bot_token'));
        render(binding());
        typeToken(TOKEN);
        click('Connect');
        expect(shown()).toMatch(/did not accept/i);
        expect(tokenField()).not.toBeNull();
    });

    it('shows the connected bot with a link to it, and no token field', () => {
        render(binding({ telegram: CONNECTION }));
        expect(shown()).toContain('@desk_bot');
        const link = (fixture.nativeElement as HTMLElement).querySelector<HTMLAnchorElement>(
            'a[href="https://t.me/desk_bot"]'
        );
        expect(link).not.toBeNull();
        expect(tokenField()).toBeNull();
    });

    it('disconnects only after a confirm', () => {
        chatApi.disconnectTelegram.mockReturnValue(of(undefined));
        render(binding({ telegram: CONNECTION }));

        confirmation.confirm.mockReturnValue(of(false));
        click('Disconnect');
        expect(confirmation.confirm).toHaveBeenCalledTimes(1);
        expect(chatApi.disconnectTelegram).not.toHaveBeenCalled();

        confirmation.confirm.mockReturnValue(of(true));
        click('Disconnect');
        expect(chatApi.disconnectTelegram).toHaveBeenCalledExactlyOnceWith('b-1');
    });

    it('cannot connect a desk that has a bot key: a desk uses the bot API or Telegram', () => {
        render(binding({ bot_api_enabled: true }));
        typeToken(TOKEN);
        expect(button('Connect')?.disabled).toBe(true);
        button('Connect')?.click();
        expect(chatApi.connectTelegram).not.toHaveBeenCalled();
    });

    it('shows the status only without chats:update', () => {
        render(binding(), false);
        expect(tokenField()).toBeNull();
        expect(button('Connect')).toBeUndefined();

        render(binding({ telegram: CONNECTION }), false);
        expect(shown()).toContain('@desk_bot');
        expect(button('Disconnect')).toBeUndefined();
    });

    it.each([
        { canUpdate: true, asksForNewToken: true },
        { canUpdate: false, asksForNewToken: false },
    ])(
        'says Telegram rejected the stored token, asking for a new one only of a user who can connect (canUpdate: $canUpdate)',
        ({ canUpdate, asksForNewToken }) => {
            render(
                binding({
                    telegram: CONNECTION,
                    delivery_failing_since: '2026-12-22T10:00:00+00:00',
                    delivery_last_error: 'telegram_token_rejected',
                }),
                canUpdate
            );

            expect(shown()).toMatch(/rejected the bot token/i);
            expect(shown().includes('Disconnect and connect the bot again with a new token.')).toBe(asksForNewToken);
        }
    );

    it.each([
        {
            holder: 'a named desk',
            context: { desk_name: 'Sales' },
            says: 'This bot is already connected to the desk "Sales".',
        },
        {
            holder: 'a blank name',
            context: { desk_name: '   ' },
            says: 'This bot is already connected to another desk.',
        },
        { holder: 'no name', context: null, says: 'This bot is already connected to another desk.' },
    ])('says which desk holds the bot when the server names it ($holder)', ({ context, says }) => {
        chatApi.connectTelegram.mockReturnValue(refusal(409, 'telegram_bot_in_use', null, context));
        render(binding());
        typeToken(TOKEN);

        click('Connect');

        expect(warnings()).toContain(says);
    });

    describe('the live region', () => {
        it('says a webhook conflict, as the only alert on the tab', () => {
            chatApi.connectTelegram.mockReturnValue(
                refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
            );
            render(binding());
            expect(alerts()).toHaveLength(1);
            expect(announced()).toBe('');
            typeToken(TOKEN);

            click('Connect');

            expect(announced()).toContain(OTHER_HOOK);
            expect(alerts()).toHaveLength(1);
        });

        const tokenRefusals = [
            {
                answer: 'Telegram refused the token',
                error: () => refusalError(400, 'telegram_token_rejected', 'bot_token'),
                says: /did not accept/i,
            },
            {
                answer: 'not a bot token',
                error: () => refusalError(400, 'validation_error', 'bot_token'),
                says: /BotFather/,
            },
        ];

        // The token field it focuses reads the refusal as its description; saying it again would repeat it.
        it.each(tokenRefusals)(
            'stays silent on "$answer" when the focus goes to the token field',
            async ({ error }) => {
                chatApi.connectTelegram.mockReturnValue(throwError(error));
                render(binding());
                typeToken(TOKEN);

                click('Connect');
                await fixture.whenStable();
                fixture.detectChanges();

                expect(document.activeElement).toBe(tokenField());
                expect(announced()).toBe('');
                expect(alerts()).toHaveLength(1);
            }
        );

        it.each(tokenRefusals)(
            'says "$answer" with the field it is about when the user moved the focus outside the tab',
            async ({ error, says }) => {
                const answer = new Subject<ChatBinding>();
                chatApi.connectTelegram.mockReturnValue(answer);
                render(binding());
                typeToken(TOKEN);
                click('Connect');
                const elsewhere = document.createElement('input');
                document.body.append(elsewhere);
                try {
                    elsewhere.focus();

                    answer.error(error());
                    fixture.detectChanges();
                    await fixture.whenStable();
                    // The announcement is made once the tab is redrawn: one more pass shows it.
                    fixture.detectChanges();

                    expect(document.activeElement).toBe(elsewhere);
                    expect(announced()).toMatch(/^Bot token: /);
                    expect(announced()).toMatch(says);
                    expect(alerts()).toHaveLength(1);
                } finally {
                    elsewhere.remove();
                }
            }
        );

        // The server's detail is its code: the tab's own words are what the user reads and hears.
        it.each([
            { answer: 'Telegram unreachable', reply: () => refusal(503, 'telegram_unavailable'), says: /reached/i },
            {
                answer: 'another change in progress',
                reply: () => refusal(409, 'telegram_change_in_progress'),
                says: /in progress/i,
            },
        ])('says "$answer" in the words the tab shows, as the only alert on the tab', ({ reply, says }) => {
            chatApi.connectTelegram.mockReturnValue(reply());
            render(binding());
            typeToken(TOKEN);

            click('Connect');

            expect(announced()).toMatch(says);
            expect(warnings()).toContain(announced());
            expect(alerts()).toHaveLength(1);
        });

        it.each([
            {
                clearedBy: 'editing the token',
                reply: () => refusal(503, 'telegram_unavailable'),
                then: () => typeToken('222:BBH9f8Kq2c7XvYbN4pLmR1sT6uW0zEjDdQo'),
            },
            {
                clearedBy: 'Cancel',
                reply: () => refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK }),
                then: () => click('Cancel'),
            },
            {
                clearedBy: 'sending again',
                reply: () => refusal(503, 'telegram_unavailable'),
                then: () => {
                    chatApi.connectTelegram.mockReturnValue(new Subject<ChatBinding>());
                    click('Connect');
                },
            },
        ])('falls silent on $clearedBy', ({ reply, then }) => {
            chatApi.connectTelegram.mockReturnValue(reply());
            render(binding());
            typeToken(TOKEN);
            click('Connect');
            expect(announced()).not.toBe('');

            then();

            expect(announced()).toBe('');
            expect(alerts()).toHaveLength(1);
        });
    });

    it('ties the token refusal to the field only while it shows', () => {
        chatApi.connectTelegram.mockReturnValue(refusal(400, 'validation_error', 'bot_token'));
        render(binding());
        typeToken('not-a-token');
        const describedBefore = describedBy();
        expect(tokenField()?.getAttribute('aria-invalid')).toBeNull();

        click('Connect');

        const added = describedBy().filter((id) => !describedBefore.includes(id));
        expect(added).toHaveLength(1);
        expect(document.getElementById(added[0])?.textContent).toMatch(/BotFather/);
        expect(tokenField()?.getAttribute('aria-invalid')).toBe('true');

        typeToken(TOKEN);

        expect(describedBy()).not.toContain(added[0]);
        expect(document.getElementById(added[0])).toBeNull();
        expect(tokenField()?.getAttribute('aria-invalid')).toBeNull();
        for (const id of describedBy()) expect(document.getElementById(id)).not.toBeNull();
    });

    describe('a refused disconnect', () => {
        it('says another change is in progress above Disconnect, without a toast, until a new Disconnect', () => {
            confirmation.confirm.mockReturnValue(of(true));
            chatApi.disconnectTelegram.mockReturnValue(refusal(409, 'telegram_change_in_progress'));
            render(binding({ telegram: CONNECTION }));

            click('Disconnect');

            const callout = warnings().find((text) => /in progress/i.test(text));
            expect(callout).toBeDefined();
            expect(announced()).toBe(callout);
            expect(toast.error).not.toHaveBeenCalled();
            expect(button('Disconnect')).toBeDefined();

            chatApi.disconnectTelegram.mockReturnValue(new Subject<void>());
            click('Disconnect');

            expect(warnings().some((text) => /in progress/i.test(text))).toBe(false);
            expect(announced()).toBe('');
        });

        it('keeps the callout when the new Disconnect is not confirmed', () => {
            chatApi.disconnectTelegram.mockReturnValue(refusal(409, 'telegram_change_in_progress'));
            render(binding({ telegram: CONNECTION }));
            confirmation.confirm.mockReturnValue(of(true));
            click('Disconnect');

            confirmation.confirm.mockReturnValue(of(false));
            click('Disconnect');

            expect(warnings().some((text) => /in progress/i.test(text))).toBe(true);
        });

        it('does not bring the callout back once the desk, disconnected meanwhile, is connected again', () => {
            confirmation.confirm.mockReturnValue(of(true));
            chatApi.disconnectTelegram.mockReturnValue(refusal(409, 'telegram_change_in_progress'));
            render(binding({ telegram: CONNECTION }));
            click('Disconnect');
            expect(warnings().some((text) => /in progress/i.test(text))).toBe(true);

            // The other change was a disconnect: the desk shows as not connected, and the user connects it again.
            fixture.componentRef.setInput('binding', binding());
            fixture.detectChanges();
            chatApi.connectTelegram.mockReturnValue(of(binding({ telegram: CONNECTION })));
            typeToken(TOKEN);
            click('Connect');

            expect(shown()).toContain('@desk_bot');
            expect(warnings().some((text) => /in progress/i.test(text))).toBe(false);
            expect(announced()).toBe('');
        });

        it('shows any other failure as an error toast, not a callout', () => {
            confirmation.confirm.mockReturnValue(of(true));
            chatApi.disconnectTelegram.mockReturnValue(refusal(503, 'telegram_unavailable'));
            render(binding({ telegram: CONNECTION }));

            click('Disconnect');

            expect(toast.error).toHaveBeenCalledTimes(1);
            expect(warnings()).toEqual([]);
            expect(shown()).toContain('@desk_bot');
        });
    });

    // The pressed button is disabled or removed by then, so the browser has dropped the focus to the page.
    describe('the focus after an action', () => {
        /** Clicks a button and waits until the tab is redrawn. */
        async function act(label: string): Promise<void> {
            click(label);
            await fixture.whenStable();
        }

        it.each([
            {
                answer: 'connected',
                reply: () => of(binding({ telegram: CONNECTION })),
                target: (): Element | null | undefined => button('Disconnect'),
                focus: 'Disconnect',
            },
            {
                answer: 'a webhook conflict',
                reply: () => refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK }),
                target: (): Element | null | undefined => button('Replace'),
                focus: 'Replace',
            },
            {
                answer: 'Telegram refused the token',
                reply: () => refusal(400, 'telegram_token_rejected', 'bot_token'),
                target: tokenField,
                focus: 'the token field',
            },
            {
                answer: 'not a bot token',
                reply: () => refusal(400, 'validation_error', 'bot_token'),
                target: tokenField,
                focus: 'the token field',
            },
            {
                answer: 'Telegram unreachable',
                reply: () => refusal(503, 'telegram_unavailable'),
                target: (): Element | null | undefined => button('Connect'),
                focus: 'Connect',
            },
            {
                answer: 'another change in progress',
                reply: () => refusal(409, 'telegram_change_in_progress'),
                target: (): Element | null | undefined => button('Connect'),
                focus: 'Connect',
            },
        ])('goes to $focus when Connect is answered "$answer"', async ({ reply, target }) => {
            chatApi.connectTelegram.mockReturnValue(reply());
            render(binding());
            typeToken(TOKEN);

            await act('Connect');

            expect(target()).toBeTruthy();
            expect(document.activeElement).toBe(target());
        });

        it('goes to Disconnect once a Replace connects the bot', async () => {
            chatApi.connectTelegram.mockReturnValueOnce(
                refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
            );
            chatApi.connectTelegram.mockReturnValue(of(binding({ telegram: CONNECTION })));
            render(binding());
            typeToken(TOKEN);
            await act('Connect');
            (document.activeElement as HTMLElement | null)?.blur();

            await act('Replace');

            expect(document.activeElement).toBe(button('Disconnect'));
        });

        it('goes back to the token field on Cancel', async () => {
            chatApi.connectTelegram.mockReturnValue(
                refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
            );
            render(binding());
            typeToken(TOKEN);
            await act('Connect');
            (document.activeElement as HTMLElement | null)?.blur();

            await act('Cancel');

            expect(document.activeElement).toBe(tokenField());
        });

        it.each([
            {
                answer: 'disconnected',
                reply: () => of(undefined),
                target: (): Element | null | undefined => tokenField(),
                focus: 'the token field',
            },
            {
                answer: 'a failure',
                reply: () => throwError(() => new HttpErrorResponse({ status: 500 })),
                target: (): Element | null | undefined => button('Disconnect'),
                focus: 'Disconnect',
            },
            {
                answer: 'another change in progress',
                reply: () => refusal(409, 'telegram_change_in_progress'),
                target: (): Element | null | undefined => button('Disconnect'),
                focus: 'Disconnect',
            },
        ])('goes to $focus when Disconnect is answered with $answer', async ({ reply, target }) => {
            confirmation.confirm.mockReturnValue(of(true));
            chatApi.disconnectTelegram.mockReturnValue(reply());
            render(binding({ telegram: CONNECTION }));

            await act('Disconnect');

            expect(target()).toBeTruthy();
            expect(document.activeElement).toBe(target());
        });

        it('stays where the user moved it outside the tab while the connect ran', async () => {
            const answer = new Subject<ChatBinding>();
            chatApi.connectTelegram.mockReturnValue(answer);
            render(binding());
            typeToken(TOKEN);
            click('Connect');
            const elsewhere = document.createElement('input');
            document.body.append(elsewhere);
            try {
                elsewhere.focus();

                answer.next(binding({ telegram: CONNECTION }));
                fixture.detectChanges();
                await fixture.whenStable();

                expect(document.activeElement).toBe(elsewhere);
            } finally {
                elsewhere.remove();
            }
        });
    });
});
