import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { of, Subject, throwError } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { CHAT_BINDING_DEFAULTS, ChatBinding, ChatTelegramWebhookStatus } from '../../models/chat.model';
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

/** Where Telegram sends the bot's updates, as `GET .../telegram/webhook` answers it. */
const webhook = (overrides: Partial<ChatTelegramWebhookStatus> = {}): ChatTelegramWebhookStatus => ({
    url: CONNECTION.webhook_url,
    points_here: true,
    pending_update_count: 0,
    last_error_message: null,
    last_error_at: null,
    ...overrides,
});
const POINTS_HERE = webhook();
const ELSEWHERE = webhook({ url: OTHER_HOOK, points_here: false });
const NO_WEBHOOK = webhook({ url: '', points_here: false });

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
    const chatApi = {
        connectTelegram: vi.fn(),
        disconnectTelegram: vi.fn(),
        getTelegramWebhook: vi.fn(),
        reconnectTelegramWebhook: vi.fn(),
    };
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

    /** The label of the token field: "Bot token" to connect a bot, "New bot token" to change the connected one's. */
    function tokenLabel(): HTMLLabelElement | undefined {
        return Array.from(host().querySelectorAll('label')).find((candidate) =>
            ['Bot token', 'New bot token'].includes(candidate.textContent?.trim() ?? '')
        );
    }

    /** The token field, found by its label as a screen reader finds it. */
    function tokenField(): HTMLInputElement | null {
        const label = tokenLabel();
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

    /** The warning callouts shown, as their text: the tab's hint messages and the registration card's warnings. */
    function warnings(): string[] {
        return Array.from(host().querySelectorAll('app-hint-message, .telegram-connection__warning')).map(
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
        chatApi.getTelegramWebhook.mockReturnValue(of(POINTS_HERE));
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

    it.each([
        { flow: 'connecting a bot', desk: () => binding(), open: () => undefined, send: 'Connect' },
        {
            flow: "changing the connected bot's token",
            desk: () => binding({ telegram: CONNECTION }),
            open: () => click('Change token'),
            send: 'Save token',
        },
    ])(
        'shows where the bot sends its updates now and replaces that only when the user asks, $flow',
        ({ desk, open, send }) => {
            chatApi.connectTelegram.mockReturnValueOnce(
                refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
            );
            chatApi.connectTelegram.mockReturnValue(of(binding({ telegram: CONNECTION })));
            render(desk());
            open();
            typeToken(TOKEN);
            click(send);
            expect(shown()).toContain(OTHER_HOOK);

            click('Replace');
            expect(chatApi.connectTelegram).toHaveBeenCalledTimes(2);
            expect(chatApi.connectTelegram).toHaveBeenLastCalledWith('b-1', {
                bot_token: TOKEN,
                replace_webhook: true,
            });
            expect(tokenField()).toBeNull();
            expect(shown()).not.toContain(OTHER_HOOK);
        }
    );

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
        expect(button('Change token')).toBeUndefined();
    });

    describe("changing the connected bot's token", () => {
        const REJECTED = {
            telegram: CONNECTION,
            delivery_failing_since: '2026-12-22T10:00:00+00:00',
            delivery_last_error: 'telegram_token_rejected',
        };

        it('sends the new token as a connect that replaces no other webhook, and shows the desk it answers', () => {
            const answer = binding({ telegram: CONNECTION });
            chatApi.connectTelegram.mockReturnValue(of(answer));
            render(binding(REJECTED));
            const emitted: ChatBinding[] = [];
            fixture.componentInstance.bindingChange.subscribe((desk) => emitted.push(desk));

            click('Change token');
            expect(tokenLabel()?.textContent?.trim()).toBe('New bot token');
            expect(button('Disconnect')).toBeUndefined();
            typeToken(TOKEN);
            click('Save token');

            expect(chatApi.connectTelegram).toHaveBeenCalledExactlyOnceWith('b-1', {
                bot_token: TOKEN,
                replace_webhook: false,
            });
            expect(emitted).toEqual([answer]);
            // The same bot shows as before: the toast is what says the new token is in use.
            expect(toast.success).toHaveBeenCalledTimes(1);
            expect(tokenField()).toBeNull();
            expect(shown()).not.toMatch(/rejected the bot token/i);
            expect(button('Change token')).toBeDefined();
            expect(button('Disconnect')).toBeDefined();
        });

        it('keeps the field after Telegram refuses the token, and Cancel drops the token and the refusal', () => {
            chatApi.connectTelegram.mockReturnValue(refusal(400, 'telegram_token_rejected', 'bot_token'));
            render(binding({ telegram: CONNECTION }));
            click('Change token');
            typeToken(TOKEN);
            click('Save token');
            expect(shown()).toMatch(/did not accept/i);
            expect(tokenField()).not.toBeNull();

            click('Cancel');

            expect(tokenField()).toBeNull();
            expect(shown()).not.toMatch(/did not accept/i);
            expect(button('Disconnect')).toBeDefined();

            click('Change token');
            expect(tokenField()?.value).toBe('');
            expect(shown()).not.toMatch(/did not accept/i);
            expect(chatApi.connectTelegram).toHaveBeenCalledTimes(1);
            expect(toast.success).not.toHaveBeenCalled();
        });

        // The desk shows the same way after either answer; only the toast tells the user which bot answers now.
        it.each([
            { answer: 'another bot', botUsername: 'new_desk_bot', says: 'Telegram bot changed to @new_desk_bot' },
            { answer: 'the same bot', botUsername: 'desk_bot', says: 'Telegram bot token changed' },
        ])('says in a toast when the new token is of $answer', ({ botUsername, says }) => {
            chatApi.connectTelegram.mockReturnValue(
                of(binding({ telegram: { ...CONNECTION, bot_username: botUsername } }))
            );
            render(binding({ telegram: CONNECTION }));
            click('Change token');
            typeToken(TOKEN);

            click('Save token');

            expect(toast.success).toHaveBeenCalledExactlyOnceWith(says);
        });

        it('leaves no typed token behind when the bot is disconnected meanwhile', () => {
            confirmation.confirm.mockReturnValue(of(true));
            chatApi.disconnectTelegram.mockReturnValue(of(undefined));
            render(binding({ telegram: CONNECTION }));
            click('Change token');
            typeToken(TOKEN);

            // The settings dialog's switch to Bridge disconnects while the token field shows.
            fixture.componentInstance.confirmAndDisconnect().subscribe();
            fixture.detectChanges();

            expect(chatApi.disconnectTelegram).toHaveBeenCalledExactlyOnceWith('b-1');
            expect(button('Connect')).toBeDefined();
            expect(tokenField()?.value).toBe('');
            expect(button('Connect')?.disabled).toBe(true);
        });
    });

    describe('while the settings dialog saves the desk', () => {
        it.each([
            {
                state: 'a token typed to connect',
                desk: () => binding(),
                arrange: () => typeToken(TOKEN),
                locked: ['Connect'],
                open: [] as string[],
                tryAnyway: (tab: ChatTelegramConnectionComponent) => tab.connect(),
                fieldShown: true,
            },
            {
                state: 'a connected bot',
                desk: () => binding({ telegram: CONNECTION }),
                arrange: () => confirmation.confirm.mockReturnValue(of(true)),
                locked: ['Change token', 'Disconnect'],
                open: [] as string[],
                tryAnyway: (tab: ChatTelegramConnectionComponent) => {
                    tab.startTokenChange();
                    tab.disconnect();
                },
                fieldShown: false,
            },
            {
                state: 'a new token typed for the connected bot',
                desk: () => binding({ telegram: CONNECTION }),
                arrange: () => {
                    click('Change token');
                    typeToken(TOKEN);
                },
                locked: ['Save token'],
                open: ['Cancel'],
                tryAnyway: (tab: ChatTelegramConnectionComponent) => tab.connect(),
                fieldShown: true,
            },
            {
                state: 'a webhook conflict',
                desk: () => binding(),
                arrange: () => {
                    chatApi.connectTelegram.mockReturnValueOnce(
                        refusal(409, 'telegram_webhook_conflict', null, { current_url: OTHER_HOOK })
                    );
                    typeToken(TOKEN);
                    click('Connect');
                },
                locked: ['Replace'],
                open: ['Cancel'],
                tryAnyway: (tab: ChatTelegramConnectionComponent) => tab.replaceWebhook(),
                fieldShown: true,
            },
            {
                state: 'a bot without a webhook',
                desk: () => binding({ telegram: CONNECTION }),
                arrange: () => {
                    chatApi.getTelegramWebhook.mockReturnValue(of(NO_WEBHOOK));
                    click('Check');
                },
                locked: ['Register'],
                open: [] as string[],
                tryAnyway: (tab: ChatTelegramConnectionComponent) => tab.reconnectWebhook(),
                fieldShown: false,
            },
        ])('changes nothing with $state', ({ desk, arrange, locked, open, tryAnyway, fieldShown }) => {
            render(desk());
            arrange();
            const connectsBefore = chatApi.connectTelegram.mock.calls.length;

            fixture.componentRef.setInput('disabled', true);
            fixture.detectChanges();

            for (const label of locked) expect(button(label)?.disabled).toBe(true);
            for (const label of open) expect(button(label)?.disabled).toBe(false);
            tryAnyway(fixture.componentInstance);
            fixture.detectChanges();
            expect(chatApi.connectTelegram).toHaveBeenCalledTimes(connectsBefore);
            expect(chatApi.disconnectTelegram).not.toHaveBeenCalled();
            expect(chatApi.reconnectTelegramWebhook).not.toHaveBeenCalled();
            expect(tokenField() !== null).toBe(fieldShown);
        });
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
            expect(shown().includes('Change the token to a new one from @BotFather.')).toBe(asksForNewToken);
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

        it.each([
            {
                via: 'Save token',
                finish: async () => {
                    chatApi.connectTelegram.mockReturnValue(of(binding({ telegram: CONNECTION })));
                    typeToken(TOKEN);
                    await act('Save token');
                },
            },
            { via: 'Cancel', finish: () => act('Cancel') },
        ])('goes back to Change token after $via', async ({ finish }) => {
            render(binding({ telegram: CONNECTION }));
            await act('Change token');
            expect(document.activeElement).toBe(tokenField());

            await finish();

            expect(button('Change token')).toBeTruthy();
            expect(document.activeElement).toBe(button('Change token'));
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

    describe("where Telegram sends the connected bot's updates", () => {
        it('reads it for a connected desk, warning of nothing and offering no Register when the desk gets them', () => {
            render(binding({ telegram: CONNECTION }));

            expect(chatApi.getTelegramWebhook).toHaveBeenCalledExactlyOnceWith('b-1');
            expect(warnings()).toEqual([]);
            expect(button('Register')).toBeUndefined();
        });

        it('reads nothing for a desk without Telegram', () => {
            render(binding());

            expect(chatApi.getTelegramWebhook).not.toHaveBeenCalled();
        });

        it.each([
            { change: 'another bot', telegram: { ...CONNECTION, bot_username: 'new_desk_bot' }, reads: 2 },
            {
                change: 'the same bot connected again',
                telegram: { ...CONNECTION, connected_at: '2026-12-23T09:00:00+00:00' },
                reads: 2,
            },
            { change: 'none (the same connection emitted again)', telegram: { ...CONNECTION }, reads: 1 },
        ])('reads it again when the connection changes: $change', ({ telegram, reads }) => {
            render(binding({ telegram: CONNECTION }));

            fixture.componentRef.setInput('binding', binding({ telegram, name: 'Support desk' }));
            fixture.detectChanges();

            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(reads);
        });

        it('reads it again on each Check and says what it found, not starting another read while one runs', () => {
            render(binding({ telegram: CONNECTION }));
            expect(announced()).toBe('');
            const answer = new Subject<ChatTelegramWebhookStatus>();
            chatApi.getTelegramWebhook.mockReturnValue(answer);

            click('Check');

            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(2);
            expect(announced()).not.toBe('');

            fixture.componentInstance.checkWebhook();
            fixture.detectChanges();
            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(2);

            answer.next(ELSEWHERE);
            fixture.detectChanges();
            expect(announced()).toContain(OTHER_HOOK);

            const thirdAddress = 'https://third.example.com/hook';
            chatApi.getTelegramWebhook.mockReturnValue(of(webhook({ url: thirdAddress, points_here: false })));
            click('Check');

            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(3);
            expect(announced()).toContain(thirdAddress);
        });

        // Only the check the user asked for is said: a later re-read of a new connection must not talk over the tab.
        it.each([
            {
                after: 'Check',
                then: 'the same bot connected again',
                initial: POINTS_HERE,
                arrange: () => click('Check'),
                changes: [{ ...CONNECTION, connected_at: '2026-12-23T09:00:00+00:00' }],
                reads: 1,
            },
            {
                after: 'Check',
                then: 'a disconnect and a new connect',
                initial: POINTS_HERE,
                arrange: () => click('Check'),
                changes: [null, { ...CONNECTION, connected_at: '2026-12-23T09:00:00+00:00' }],
                reads: 1,
            },
            {
                after: 'a successful Register',
                then: 'another bot',
                initial: NO_WEBHOOK,
                arrange: () => {
                    chatApi.reconnectTelegramWebhook.mockReturnValue(of(binding({ telegram: CONNECTION })));
                    click('Register');
                },
                changes: [{ ...CONNECTION, bot_username: 'new_desk_bot' }],
                reads: 1,
            },
            {
                after: 'Check and a Save token answered with a webhook conflict',
                then: 'the same bot connected again',
                initial: POINTS_HERE,
                arrange: () => {
                    click('Check');
                    chatApi.connectTelegram.mockReturnValue(
                        refusal(409, 'telegram_webhook_conflict', null, {
                            current_url: 'https://conflict.example.com/hook',
                        })
                    );
                    click('Change token');
                    typeToken(TOKEN);
                    click('Save token');
                },
                changes: [{ ...CONNECTION, connected_at: '2026-12-23T09:00:00+00:00' }],
                reads: 1,
            },
        ])('after $after, reads it again but says nothing new when $then', ({ initial, arrange, changes, reads }) => {
            chatApi.getTelegramWebhook.mockReturnValueOnce(of(initial));
            render(binding({ telegram: CONNECTION }));
            arrange();
            const said = announced();
            expect(said).not.toBe('');
            const readsBefore = chatApi.getTelegramWebhook.mock.calls.length;
            // What a re-read finds differs from what was said, so saying it would change the live region.
            chatApi.getTelegramWebhook.mockReturnValue(of(ELSEWHERE));

            for (const telegram of changes) {
                fixture.componentRef.setInput('binding', binding({ telegram }));
                fixture.detectChanges();
            }

            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(readsBefore + reads);
            expect(announced()).toBe(said);
        });

        it.each([
            {
                status: 'points here, its last delivery failed',
                webhook: webhook({
                    last_error_message: 'Connection timed out',
                    last_error_at: '2026-12-23T12:00:00+00:00',
                }),
                canUpdate: true,
                warning: /Connection timed out.*Dec 23, 2026/,
                reconnect: false,
            },
            {
                status: 'points here, its last delivery failed at no known time',
                webhook: webhook({ last_error_message: 'Connection timed out', last_error_at: null }),
                canUpdate: true,
                warning: /Connection timed out$/,
                reconnect: false,
            },
            {
                status: 'another address',
                webhook: ELSEWHERE,
                canUpdate: true,
                warning: /./,
                reconnect: true,
            },
            { status: 'no webhook', webhook: NO_WEBHOOK, canUpdate: true, warning: /./, reconnect: true },
            {
                status: 'another address, seen without chats:update',
                webhook: ELSEWHERE,
                canUpdate: false,
                warning: /./,
                reconnect: false,
            },
            {
                status: 'no webhook, seen without chats:update',
                webhook: NO_WEBHOOK,
                canUpdate: false,
                warning: /./,
                reconnect: false,
            },
        ])('warns when it $status (Register offered: $reconnect)', ({ webhook, canUpdate, warning, reconnect }) => {
            chatApi.getTelegramWebhook.mockReturnValue(of(webhook));

            render(binding({ telegram: CONNECTION }), canUpdate);

            expect(warnings()).toEqual([expect.stringMatching(warning)]);
            expect(button('Register') !== undefined).toBe(reconnect);
        });

        it.each([
            { failure: 'a 502 without a code', reply: () => throwError(() => new HttpErrorResponse({ status: 502 })) },
            { failure: 'Telegram unreachable', reply: () => refusal(503, 'telegram_unavailable') },
            { failure: 'the desk disconnected', reply: () => refusal(409, 'telegram_not_connected') },
            { failure: 'the token refused', reply: () => refusal(400, 'telegram_token_rejected') },
            { failure: 'any other failure', reply: () => throwError(() => new HttpErrorResponse({ status: 500 })) },
        ])('shows a read that failed ($failure) unlike a read that succeeded, offering no Register', ({ reply }) => {
            render(binding({ telegram: CONNECTION }));
            const succeeded = shown();
            chatApi.getTelegramWebhook.mockReturnValue(reply());

            render(binding({ telegram: CONNECTION }));

            expect(shown()).not.toBe(succeeded);
            expect(button('Register')).toBeUndefined();
        });

        it('asks before taking the bot from another address, naming it, and registers only once confirmed', () => {
            const address = 'https://other.example.com/hook?bot=1&x=<b>';
            chatApi.getTelegramWebhook.mockReturnValue(of(webhook({ url: address, points_here: false })));
            chatApi.reconnectTelegramWebhook.mockReturnValue(new Subject<ChatBinding>());
            render(binding({ telegram: CONNECTION }));

            confirmation.confirm.mockReturnValue(of(false));
            click('Register');

            expect(confirmation.confirm).toHaveBeenCalledTimes(1);
            // The message is HTML: the address is shown as text, never as markup.
            expect(confirmation.confirm.mock.lastCall?.[0].message).toContain(
                'https://other.example.com/hook?bot=1&amp;x=&lt;b&gt;'
            );
            expect(chatApi.reconnectTelegramWebhook).not.toHaveBeenCalled();

            confirmation.confirm.mockReturnValue(of(true));
            click('Register');

            expect(chatApi.reconnectTelegramWebhook).toHaveBeenCalledExactlyOnceWith('b-1');
        });

        it('registers a bot without a webhook at once: no other address loses it', () => {
            chatApi.getTelegramWebhook.mockReturnValue(of(NO_WEBHOOK));
            chatApi.reconnectTelegramWebhook.mockReturnValue(new Subject<ChatBinding>());
            render(binding({ telegram: CONNECTION }));

            click('Register');

            expect(confirmation.confirm).not.toHaveBeenCalled();
            expect(chatApi.reconnectTelegramWebhook).toHaveBeenCalledExactlyOnceWith('b-1');
        });

        it('once registered, shows the desk answered, reads the webhook back once and says what it found', () => {
            const answer = binding({ telegram: CONNECTION, updated_at: '2026-12-23T12:00:00+00:00' });
            chatApi.getTelegramWebhook.mockReturnValueOnce(of(ELSEWHERE));
            chatApi.getTelegramWebhook.mockReturnValue(of(webhook({ last_error_message: 'Read timeout expired' })));
            chatApi.reconnectTelegramWebhook.mockReturnValue(of(answer));
            confirmation.confirm.mockReturnValue(of(true));
            render(binding({ telegram: CONNECTION }));
            const emitted: ChatBinding[] = [];
            fixture.componentInstance.bindingChange.subscribe((desk) => emitted.push(desk));

            click('Register');

            expect(emitted).toEqual([answer]);
            expect(toast.success).toHaveBeenCalledTimes(1);
            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(2);
            expect(announced()).toContain('Read timeout expired');
            expect(button('Register')).toBeUndefined();
        });

        const OTHER_FAILURE = () =>
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 500,
                        error: {
                            type: 'server_error',
                            errors: [{ code: 'error', detail: 'Webhook store is down', attr: null }],
                        },
                    })
            );

        it.each([
            {
                failure: 'another change in progress',
                reply: () => refusal(409, 'telegram_change_in_progress'),
                carries: '',
            },
            { failure: 'Telegram unreachable', reply: () => refusal(503, 'telegram_unavailable'), carries: '' },
            { failure: 'the desk disconnected', reply: () => refusal(409, 'telegram_not_connected'), carries: '' },
            { failure: 'the token refused', reply: () => refusal(400, 'telegram_token_rejected'), carries: '' },
            { failure: 'any other failure', reply: OTHER_FAILURE, carries: 'Webhook store is down' },
        ])(
            'shows and says why Register failed ($failure), offering to try again until the webhook is read again',
            ({ reply, carries }) => {
                chatApi.getTelegramWebhook.mockReturnValue(of(NO_WEBHOOK));
                chatApi.reconnectTelegramWebhook.mockReturnValue(reply());
                render(binding({ telegram: CONNECTION }));
                const before = warnings();

                click('Register');

                const refusalShown = warnings().filter((text) => !before.includes(text));
                expect(refusalShown).toHaveLength(1);
                expect(refusalShown[0]).toContain(carries);
                expect(announced()).not.toBe('');
                expect(announced()).toContain(carries);
                expect(button('Try again')?.disabled).toBe(false);

                click('Check');

                expect(warnings()).toEqual(before);
                expect(button('Register')).toBeDefined();
            }
        );

        it("tells Telegram's own refusal of the address apart from the desk, the token or the server standing in the way", () => {
            chatApi.getTelegramWebhook.mockReturnValue(of(NO_WEBHOOK));
            render(binding({ telegram: CONNECTION }));
            const titleAfterRegister = (reply: () => ReturnType<typeof refusal>) => {
                chatApi.reconnectTelegramWebhook.mockReturnValue(reply());
                click('Register');
                const title = host().querySelector('.telegram-connection__warning-title')?.textContent?.trim() ?? '';
                click('Check');
                return title;
            };

            const telegramRefused = titleAfterRegister(() => refusal(503, 'telegram_unavailable'));
            const otherRefusals = [
                titleAfterRegister(() => refusal(409, 'telegram_change_in_progress')),
                titleAfterRegister(() => refusal(409, 'telegram_not_connected')),
                titleAfterRegister(() => refusal(400, 'telegram_token_rejected')),
                titleAfterRegister(OTHER_FAILURE),
            ];

            expect(telegramRefused).not.toBe('');
            expect(otherRefusals.every((title) => title !== '')).toBe(true);
            expect(otherRefusals).not.toContain(telegramRefused);
        });

        it('locks Register and Check while Register runs, sending nothing more meanwhile', () => {
            chatApi.getTelegramWebhook.mockReturnValue(of(NO_WEBHOOK));
            chatApi.reconnectTelegramWebhook.mockReturnValue(new Subject<ChatBinding>());
            render(binding({ telegram: CONNECTION }));
            const tab = fixture.componentInstance;

            click('Register');

            expect(tab.isBusy()).toBe(true);
            expect(button('Registering…')?.disabled).toBe(true);
            expect(button('Check')?.disabled).toBe(true);
            tab.reconnectWebhook();
            tab.checkWebhook();
            fixture.detectChanges();
            expect(chatApi.reconnectTelegramWebhook).toHaveBeenCalledTimes(1);
            expect(chatApi.getTelegramWebhook).toHaveBeenCalledTimes(1);
        });

        it('shows the whole address Telegram sends to when it cannot be read as a URL', () => {
            chatApi.getTelegramWebhook.mockReturnValue(of(webhook({ url: 'not an address', points_here: false })));

            render(binding({ telegram: CONNECTION }));

            expect(host().textContent).toContain('not an address');
        });
    });
});
