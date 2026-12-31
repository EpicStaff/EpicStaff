import { Clipboard } from '@angular/cdk/clipboard';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { FlowsApiService } from '../../../flows/services/flows-api.service';
import {
    CHAT_BINDING_DEFAULTS,
    ChatBinding,
    ChatBindingLimits,
    ChatBindingWithSecret,
    ChatContractCheck,
    ChatContractMissing,
    ChatTelegramWebhookStatus,
} from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatBindingsDialogComponent, ChatBindingsDialogData } from './chat-bindings-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const API_URL = 'http://api/';

const binding = (overrides: Partial<ChatBinding>): ChatBinding => ({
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

const NOTHING_MISSING: ChatContractMissing = {
    missing_start_node: false,
    missing_end_node: false,
    start_variables: [],
    end_outputs: [],
};

const contractCheck = (
    contract_errors: string[] = [],
    contract_missing: ChatContractMissing = NOTHING_MISSING
): ChatContractCheck => ({ contract_errors, contract_missing });

/** Telegram's answer on where a connected desk's bot sends its updates. */
const webhookPointingHere = (overrides: Partial<ChatTelegramWebhookStatus> = {}): ChatTelegramWebhookStatus => ({
    url: 'https://chat.example.com/chat/telegram/v1/bindings/b-1/updates',
    points_here: true,
    pending_update_count: 0,
    last_error_message: null,
    last_error_at: null,
    ...overrides,
});

const LIMITS: ChatBindingLimits = {
    defaults: {
        token_budget_per_conversation: 50_000,
        daily_token_budget: 1_000_000,
        // 10 minutes, then hand back; close after 24 hours.
        response_time_seconds: 600,
        on_response_timeout: 'handback',
        handback_message: 'Nobody could answer in time. The bot is back.',
        close_after_seconds: 86_400,
        style: 'support',
    },
    // One day; 30 days.
    caps: {
        token_budget_per_conversation: 200_000,
        daily_token_budget: 5_000_000,
        response_time_seconds: 86_400,
        close_after_seconds: 2_592_000,
    },
};

describe('ChatBindingsDialogComponent', () => {
    let fixture: ComponentFixture<ChatBindingsDialogComponent>;
    const chatApi = {
        getBindings: vi.fn(() => of([binding({})])),
        getBindingLimits: vi.fn(() => of(LIMITS)),
        createBinding: vi.fn(),
        updateBinding: vi.fn(),
        deleteBinding: vi.fn(),
        rotateKey: vi.fn(),
        getSnippet: vi.fn(),
        checkContract: vi.fn(),
        pauseBinding: vi.fn(),
        resumeBinding: vi.fn(),
        createBotKey: vi.fn(),
        deleteBotKey: vi.fn(),
        connectTelegram: vi.fn(),
        disconnectTelegram: vi.fn(),
        getTelegramWebhook: vi.fn(),
        reconnectTelegramWebhook: vi.fn(),
    };
    const clipboard = { copy: vi.fn<(text: string) => boolean>(() => true) };
    const permissions: { can: (resource: ResourceCode, action?: ActionCode) => boolean } = {
        can: (resource) => resource === ResourceCode.Chats || resource === ResourceCode.Secrets,
    };
    const everyChatsAndSecretsAction = permissions.can;

    const dialogData: ChatBindingsDialogData = { binding: null };

    /** Opens the dialog for a binding's settings, or in create mode for null. */
    function open(edited: ChatBinding | null): ChatBindingsDialogComponent {
        dialogData.binding = edited;
        fixture = TestBed.createComponent(ChatBindingsDialogComponent);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    function text(selector: string): string[] {
        const host: HTMLElement = fixture.nativeElement;
        return Array.from(host.querySelectorAll(selector)).map(
            (node) => node.textContent?.replace(/\s+/g, ' ').trim() ?? ''
        );
    }

    /** Types `value` into the number field bound to `controlName`, as the user does. */
    function inputOf(controlName: string): HTMLInputElement {
        const host: HTMLElement = fixture.nativeElement;
        const input = host.querySelector<HTMLInputElement>(`[formControlName="${controlName}"] input`);
        if (!input) throw new Error(`No input for ${controlName}`);
        return input;
    }

    function typeText(controlName: string, text: string): void {
        const input = inputOf(controlName);
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function typeNumber(controlName: string, value: number): void {
        typeText(controlName, String(value));
    }

    function originRows(): HTMLInputElement[] {
        const host: HTMLElement = fixture.nativeElement;
        return Array.from(host.querySelectorAll<HTMLInputElement>('[formControlName="allowed_origins"] input'));
    }

    function typeOrigin(row: number, text: string): void {
        const input = originRows()[row];
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function clickRemoveOrigin(row: number): void {
        const host: HTMLElement = fixture.nativeElement;
        const remove = host.querySelector<HTMLButtonElement>(`[aria-label="Remove origin, row ${row + 1}"]`);
        if (!remove) throw new Error(`No remove button on origin row ${row + 1}`);
        remove.click();
        fixture.detectChanges();
    }

    function clickAddOrigin(): void {
        const host: HTMLElement = fixture.nativeElement;
        const add = Array.from(
            host.querySelectorAll<HTMLButtonElement>('[formControlName="allowed_origins"] button')
        ).find((button) => button.textContent?.trim() === '+ Add origin');
        if (!add) throw new Error('No add origin button');
        add.click();
        fixture.detectChanges();
    }

    function clickButton(label: string): void {
        const host: HTMLElement = fixture.nativeElement;
        const button = Array.from(host.querySelectorAll<HTMLButtonElement>('footer button')).find(
            (candidate) => candidate.textContent?.trim() === label
        );
        if (!button) throw new Error(`No ${label} button`);
        button.click();
        fixture.detectChanges();
    }

    function clickSave(): void {
        clickButton('Save');
    }

    function showTab(label: string): void {
        const host: HTMLElement = fixture.nativeElement;
        const tab = Array.from(host.querySelectorAll<HTMLButtonElement>('.bindings-dialog__tabs button')).find(
            (candidate) => candidate.querySelector('.tab-btn__label')?.textContent?.trim() === label
        );
        if (!tab) throw new Error(`No ${label} tab`);
        tab.click();
        fixture.detectChanges();
    }

    const radios = (): HTMLInputElement[] =>
        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLInputElement>('input[type="radio"]'));

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        chatApi.getBindings.mockReturnValue(of([binding({})]));
        chatApi.getBindingLimits.mockReturnValue(of(LIMITS));
        chatApi.checkContract.mockReturnValue(of(contractCheck()));
        chatApi.getTelegramWebhook.mockReturnValue(of(webhookPointingHere()));
        TestBed.configureTestingModule({
            imports: [ChatBindingsDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: ChatApiService, useValue: chatApi },
                { provide: FlowsApiService, useValue: { getGraphsLight: () => of([{ id: 5, name: 'Support flow' }]) } },
                {
                    provide: DialogRef,
                    useValue: createFakeDialogRef(),
                },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn(), confirmDelete: vi.fn() } },
                {
                    provide: ToastService,
                    useValue: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
                },
                { provide: Clipboard, useValue: clipboard },
                { provide: PermissionsService, useValue: permissions },
                { provide: DIALOG_DATA, useValue: dialogData },
            ],
        });
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        permissions.can = everyChatsAndSecretsAction;
    });

    it('sends the origin rows as a list, trimmed and without the empty ones, and leaves unchanged ones out', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({})));
        open(binding({ allowed_origins: ['https://a.example', 'https://b.example'] }));
        expect(originRows().map((row) => row.value)).toEqual(['https://a.example', 'https://b.example']);

        clickRemoveOrigin(0);
        clickAddOrigin();
        clickAddOrigin();
        typeOrigin(1, '  https://c.example ');
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', {
            allowed_origins: ['https://b.example', 'https://c.example'],
        });

        open(binding({ allowed_origins: ['https://a.example', 'https://b.example'] }));
        typeOrigin(0, ' https://a.example ');
        clickAddOrigin();
        typeNumber('max_turns', 100);
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', { max_turns: 100 });
    });

    it('refuses a typed origin with a path on Save, but saves other changes to a desk whose stored origin has one', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
        open(binding({ allowed_origins: ['https://a.example/chat'] }));
        typeNumber('max_turns', 100);
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { max_turns: 100 });

        chatApi.updateBinding.mockClear();
        open(binding({ allowed_origins: ['https://a.example/chat'] }));
        typeOrigin(0, 'https://a.example/help');
        clickSave();
        expect(chatApi.updateBinding).not.toHaveBeenCalled();
    });

    it('sends only the changed fields of a desk, a typed duration in seconds', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({})));
        // A stored duration that is no whole number of minutes stays out of the PATCH while untouched.
        let component = open(binding({ response_time_seconds: 90, close_after_seconds: 5400 }));
        component.form.controls.name.setValue('Sales');
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', { name: 'Sales' });

        component = open(binding({}));
        const controls = component.form.controls;
        controls.response_time_minutes.markAsDirty();
        controls.response_time_minutes.setValue(5);
        controls.close_after_hours.markAsDirty();
        controls.close_after_hours.setValue(48);
        controls.on_response_timeout.setValue('overdue');
        controls.handback_message.setValue('');
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', {
            response_time_seconds: 300,
            close_after_seconds: 172_800,
            on_response_timeout: 'overdue',
            handback_message: '',
        });
    });

    it('posts a new desk with what was typed and the defaults, the durations in seconds', async () => {
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        const component = open(null);
        // The fields write their first values into the inputs a microtask later.
        await fixture.whenStable();
        typeText('name', 'Portal');
        typeText('bot_display_name', 'Ava');
        component.form.controls.graph_id.setValue(5);

        clickSave();

        expect(chatApi.createBinding).toHaveBeenCalledWith({
            name: 'Portal',
            bot_display_name: 'Ava',
            operator_display_name: 'Support',
            graph_id: 5,
            allowed_origins: [],
            identity_mode: 'anonymous',
            history_window: 20,
            max_message_length: 4000,
            max_turns: 200,
            messages_per_minute: 10,
            token_budget_per_conversation: 50_000,
            daily_token_budget: 1_000_000,
            on_budget_exhausted: 'reply',
            budget_exhausted_message: 'This conversation has reached its limit.',
            handoff_enabled: true,
            style: 'support',
            response_time_seconds: 600,
            on_response_timeout: 'handback',
            handback_message: 'Nobody could answer in time. The bot is back.',
            close_after_seconds: 86_400,
        });
    });

    it('blocks a typed budget above the deployment cap, but not other edits on a stored one above a lowered cap', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ name: 'Sales' })));
        const component = open(binding({ daily_token_budget: 9_000_000 }));
        component.form.controls.name.setValue('Sales');
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { name: 'Sales' });

        chatApi.updateBinding.mockClear();
        open(binding({}));
        typeNumber('daily_token_budget', 5_000_001);
        clickSave();
        expect(chatApi.updateBinding).not.toHaveBeenCalled();
    });

    it('shows the identity secret of a created signed desk once, and closes without it', () => {
        const close = vi.mocked(TestBed.inject(DialogRef).close);
        const created: ChatBindingWithSecret = {
            ...binding({ id: 'b-2', identity_mode: 'signed' }),
            identity_secret: 'shh',
        };
        chatApi.createBinding.mockReturnValue(of(created));
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5, identity_mode: 'signed' });
        clickSave();
        expect(text('app-copy-field').join(' ')).toContain('Identity secret (shown once)');
        expect(close).not.toHaveBeenCalled();

        clickButton('Done');
        const result = close.mock.lastCall?.[0] as ChatBinding;
        expect(result.id).toBe('b-2');
        expect('identity_secret' in result).toBe(false);
    });

    it('rotates the key only after a confirm and hands the rotated desk to the opener', () => {
        const confirm = vi.mocked(TestBed.inject(ConfirmationDialogService).confirm);
        chatApi.rotateKey.mockReturnValue(of(binding({ public_key: 'pk-2' })));
        confirm.mockReturnValue(of(false));
        open(binding({}));
        clickButton('Rotate key');
        expect(chatApi.rotateKey).not.toHaveBeenCalled();

        confirm.mockReturnValue(of(true));
        clickButton('Rotate key');
        expect(chatApi.rotateKey).toHaveBeenCalledWith('b-1');

        clickButton('Cancel');
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(expect.objectContaining({ public_key: 'pk-2' }));
    });

    it('hands the opener what was saved from the close button too, and nothing when nothing was saved', () => {
        const close = vi.mocked(TestBed.inject(DialogRef).close);
        const closeButton = (): HTMLButtonElement =>
            (fixture.nativeElement as HTMLElement).querySelector('[data-test="dialog-shell-close-button"] button')!;
        open(binding({}));
        closeButton().click();
        expect(close).toHaveBeenLastCalledWith(undefined);

        vi.mocked(TestBed.inject(ConfirmationDialogService).confirm).mockReturnValue(of(true));
        chatApi.rotateKey.mockReturnValue(of(binding({ public_key: 'pk-2' })));
        open(binding({}));
        clickButton('Rotate key');
        closeButton().click();
        expect(close).toHaveBeenLastCalledWith(expect.objectContaining({ public_key: 'pk-2' }));
    });

    it('hands the opener what was saved when Escape closes the dialog', () => {
        const dialogRef = TestBed.inject(DialogRef) as unknown as FakeDialogRef;
        vi.mocked(TestBed.inject(ConfirmationDialogService).confirm).mockReturnValue(of(true));
        chatApi.rotateKey.mockReturnValue(of(binding({ public_key: 'pk-2' })));
        open(binding({}));
        clickButton('Rotate key');

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));

        expect(closeResults(dialogRef.close)).toEqual([expect.objectContaining({ public_key: 'pk-2' })]);
    });

    it("sends the General fields edited in the settings, the bot name not following the desk's name", () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ name: 'Sales', graph_id: 6 })));
        const component = open(binding({ bot_display_name: 'Ava' }));
        component.form.controls.name.setValue('Sales');
        component.form.controls.graph_id.setValue(6);
        component.form.controls.identity_mode.setValue('signed');
        clickSave();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', {
            name: 'Sales',
            graph_id: 6,
            identity_mode: 'signed',
        });
    });

    describe("the service's rules for the names visitors see", () => {
        const around = (codePoint: number): string => `Sup${String.fromCodePoint(codePoint)}port`;

        // Which characters are refused, and how they are counted, is pinned by the public-name util's spec.
        it.each([
            { mode: 'create', edited: null, field: 'bot_display_name', typed: false },
            { mode: 'settings', edited: binding({}), field: 'bot_display_name', typed: true },
            { mode: 'settings', edited: binding({}), field: 'operator_display_name', typed: true },
        ] as const)('saves nothing with a refused $field in the $mode', ({ edited, field, typed }) => {
            chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
            chatApi.updateBinding.mockReturnValue(of(binding({})));
            const component = open(edited);
            if (!edited) component.form.patchValue({ name: 'Portal', graph_id: 5 });
            const control = component.form.controls[field];
            // A new desk checks its bot name from the start; a stored desk once the name is typed in.
            if (typed) control.markAsDirty();
            control.setValue(around(0x202e));

            clickSave();

            expect(chatApi.createBinding).not.toHaveBeenCalled();
            expect(chatApi.updateBinding).not.toHaveBeenCalled();
        });

        it('lets other edits through when names stored before the rules break them, until such a name is typed in', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
            const stored = around(0x200b);
            const component = open(binding({ bot_display_name: stored, operator_display_name: stored }));
            component.form.controls.max_turns.setValue(100);
            clickSave();
            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { max_turns: 100 });

            for (const field of ['bot_display_name', 'operator_display_name'] as const) {
                chatApi.updateBinding.mockClear();
                const again = open(binding({ bot_display_name: stored, operator_display_name: stored }));
                again.form.controls[field].markAsDirty();
                again.form.controls[field].setValue(`${stored}!`);
                clickSave();
                expect(chatApi.updateBinding).not.toHaveBeenCalled();
            }
        });
    });

    it('closes with nothing when nothing was saved, and with the created desk at once when no secret is issued', () => {
        const close = vi.mocked(TestBed.inject(DialogRef).close);
        open(null);
        clickButton('Cancel');
        expect(close).toHaveBeenLastCalledWith(undefined);

        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-3' }), identity_secret: null }));
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5 });
        clickSave();
        expect(close).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'b-3' }));
    });

    it('stays open with what was typed when the server refuses the bot name, and saves once it is changed', () => {
        const close = vi.mocked(TestBed.inject(DialogRef).close);
        chatApi.createBinding.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: {
                            code: 'bot_name_taken',
                            message: 'An operator on this desk already uses this name.',
                            field: 'bot_display_name',
                        },
                    })
            )
        );
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5 });
        component.form.controls.bot_display_name.setValue('Mike');
        clickSave();
        fixture.detectChanges();
        expect(close).not.toHaveBeenCalled();
        expect(component.form.controls.name.value).toBe('Portal');

        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        component.form.controls.bot_display_name.setValue('Ava');
        fixture.detectChanges();
        clickSave();
        expect(chatApi.createBinding).toHaveBeenLastCalledWith(expect.objectContaining({ bot_display_name: 'Ava' }));
        expect(close).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'b-2' }));
    });

    describe('style and inactivity rules', () => {
        it('leaves close after out of the PATCH on an Ongoing desk', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({ style: 'ongoing' })));
            const component = open(binding({}));
            component.form.controls.style.setValue('ongoing');
            fixture.detectChanges();

            clickSave();

            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { style: 'ongoing' });
        });

        it('leaves the notice out of a create while the limits failed to load, so the server default stands', () => {
            chatApi.getBindingLimits.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
            chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
            const component = open(null);
            component.form.patchValue({
                name: 'Portal',
                graph_id: 5,
                token_budget_per_conversation: 50_000,
                daily_token_budget: 1_000_000,
                response_time_minutes: 10,
                on_response_timeout: 'handback',
                close_after_hours: 24,
            });
            clickSave();
            const body = chatApi.createBinding.mock.calls[0][0];
            expect(body).not.toHaveProperty('handback_message');
            expect(body).toEqual(expect.objectContaining({ response_time_seconds: 600, close_after_seconds: 86_400 }));

            // Typed empty, it is sent empty.
            component.form.controls.handback_message.setValue('');
            clickSave();
            expect(chatApi.createBinding.mock.calls[1][0]).toEqual(expect.objectContaining({ handback_message: '' }));
        });

        it("posts the server's default style on a new desk, and falls back to the client's only when the limits failed", () => {
            chatApi.getBindingLimits.mockReturnValue(
                of({ ...LIMITS, defaults: { ...LIMITS.defaults, style: 'ongoing' } })
            );
            chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
            const component = open(null);
            component.form.patchValue({ name: 'Portal', graph_id: 5 });
            clickSave();
            expect(chatApi.createBinding).toHaveBeenCalledWith(expect.objectContaining({ style: 'ongoing' }));

            chatApi.getBindingLimits.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
            expect(open(null).form.controls.style.value).toBe('support');
        });

        it("keeps a style picked before the limits arrived, and an existing desk's own style", () => {
            const limits$ = new Subject<ChatBindingLimits>();
            chatApi.getBindingLimits.mockReturnValue(limits$);
            const component = open(null);
            fixture.detectChanges();
            radios()[1].click();
            limits$.next({ ...LIMITS, defaults: { ...LIMITS.defaults, style: 'support' } });
            expect(component.form.controls.style.value).toBe('ongoing');

            chatApi.getBindingLimits.mockReturnValue(
                of({ ...LIMITS, defaults: { ...LIMITS.defaults, style: 'ongoing' } })
            );
            expect(open(binding({})).form.controls.style.value).toBe('support');
        });

        it('warns before saving only the changes that act on existing conversations, never on create', () => {
            const effects = (): number =>
                (fixture.nativeElement as HTMLElement).querySelectorAll(
                    '.bindings-dialog__tab:not([hidden]) .bindings-dialog__backlog li'
                ).length;
            const typeUnits = (control: { markAsDirty(): void; setValue(value: number): void }, units: number) => {
                control.markAsDirty();
                control.setValue(units);
                fixture.detectChanges();
            };

            // A new desk has no tabs and no existing conversations.
            const created = open(null);
            typeUnits(created.form.controls.close_after_hours, 1);
            typeUnits(created.form.controls.response_time_minutes, 1);
            expect((fixture.nativeElement as HTMLElement).querySelector('.bindings-dialog__backlog')).toBeNull();

            const component = open(binding({}));
            showTab('Inactivity');
            typeUnits(component.form.controls.close_after_hours, 48);
            typeUnits(component.form.controls.response_time_minutes, 20);
            expect(effects()).toBe(0);

            // Overdue only marks: a shorter response time then reaches no visitor.
            component.form.controls.on_response_timeout.setValue('overdue');
            typeUnits(component.form.controls.response_time_minutes, 1);
            expect(effects()).toBe(0);

            typeUnits(component.form.controls.close_after_hours, 1);
            expect(effects()).toBe(1);
            component.form.controls.on_response_timeout.setValue('handback');
            fixture.detectChanges();
            expect(effects()).toBe(2);
        });

        it('blocks a typed duration above the deployment cap', () => {
            open(binding({}));
            typeNumber('response_time_minutes', 1441);
            clickSave();
            expect(chatApi.updateBinding).not.toHaveBeenCalled();
        });
    });

    describe('the hint on how fast one visitor uses up the desk budget', () => {
        /** The hints the Limits tab shows, as read. */
        function limitsHints(): string[] {
            const host: HTMLElement = fixture.nativeElement;
            const limitsTab = host
                .querySelector('[formControlName="daily_token_budget"]')
                ?.closest('.bindings-dialog__tab');
            if (!limitsTab) throw new Error('No Limits tab');
            return Array.from(limitsTab.querySelectorAll('app-hint-message')).map(
                (hint) => hint.textContent?.replace(/\s+/g, ' ').trim() ?? ''
            );
        }

        it("says it for the desk's stored budgets", () => {
            open(binding({ token_budget_per_conversation: 200_000, daily_token_budget: 1_000_000 }));
            expect(limitsHints()).toEqual([
                "One visitor can use up this desk's daily budget in as few as 3 conversations.",
            ]);
        });

        it.each([
            { perConversation: 200_000, perDesk: 1_000_000, count: '3 conversations' },
            { perConversation: 100_000, perDesk: 1_000_000, count: '5 conversations' },
            { perConversation: 150_000, perDesk: 1_000_000, count: '4 conversations' },
            { perConversation: 1_000, perDesk: 5_000_000, count: '2,500 conversations' },
            { perConversation: 100_000, perDesk: 100_000, count: '1 conversation' },
            { perConversation: 200_000, perDesk: 50_000, count: '1 conversation' },
        ])(
            'counts $count for $perConversation tokens per conversation and $perDesk per desk, as typed',
            ({ perConversation, perDesk, count }) => {
                open(binding({}));
                typeNumber('token_budget_per_conversation', perConversation);
                typeNumber('daily_token_budget', perDesk);
                expect(limitsHints()).toEqual([
                    `One visitor can use up this desk's daily budget in as few as ${count}.`,
                ]);
            }
        );

        it.each([
            { field: 'token_budget_per_conversation', typed: '' },
            { field: 'daily_token_budget', typed: '' },
            { field: 'token_budget_per_conversation', typed: '0' },
            { field: 'daily_token_budget', typed: '0' },
        ])(
            'hides it while $field is "$typed", and says it again once it holds a positive number',
            ({ field, typed }) => {
                open(binding({}));
                typeText(field, typed);
                expect(limitsHints()).toEqual([]);

                typeNumber(field, 500_000);
                expect(limitsHints()).toHaveLength(1);
            }
        );

        it('hides it on a new desk while the limits failed to load, leaving both budgets empty', () => {
            chatApi.getBindingLimits.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
            open(null);
            expect(limitsHints()).toEqual([]);
        });
    });

    it('saves no new desk while the limits failed to load, the budgets left empty', () => {
        chatApi.getBindingLimits.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5 });

        clickSave();

        expect(chatApi.createBinding).not.toHaveBeenCalled();
    });

    it("says an empty name of a new desk under the field, not as the desk's defaults missing", async () => {
        const component = open(null);
        await fixture.whenStable();
        component.form.controls.graph_id.setValue(5);

        clickSave();

        const host: HTMLElement = fixture.nativeElement;
        expect(chatApi.createBinding).not.toHaveBeenCalled();
        const nameField = inputOf('name').closest('.bindings-dialog__field');
        expect(nameField?.querySelector('app-validation-errors .validation-errors__item')).not.toBeNull();
        expect(host.querySelector('.bindings-dialog__error-message')).toBeNull();
    });

    it('posts the server default budgets when the limits arrive after a create dialog opened', () => {
        const limits$ = new Subject<ChatBindingLimits>();
        chatApi.getBindingLimits.mockReturnValue(limits$);
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        const component = open(null);
        limits$.next(LIMITS);
        fixture.detectChanges();
        component.form.patchValue({ name: 'Portal', graph_id: 5 });

        clickSave();

        expect(chatApi.createBinding).toHaveBeenCalledWith(
            expect.objectContaining({ token_budget_per_conversation: 50_000, daily_token_budget: 1_000_000 })
        );
    });

    it("offers one Integration tab on a desk's settings, and no tab but General on create", () => {
        // A new desk shows its General fields alone, without a tab bar or a way to connect it anywhere.
        open(null);
        expect(text('.bindings-dialog__tabs .tab-btn__label')).toEqual([]);
        expect((fixture.nativeElement as HTMLElement).querySelector('[aria-label="Connect through"]')).toBeNull();

        open(binding({}));
        const tabs = text('.bindings-dialog__tabs .tab-btn__label');
        expect(tabs).toContain('Integration');
        expect(tabs).not.toContain('Bot API');
        expect(tabs).not.toContain('Telegram');
    });

    describe('the Integration tab', () => {
        const KEY = 'cbk_once-only-secret';
        const CONNECTION = {
            bot_username: 'desk_bot',
            webhook_url: 'https://chat.example.com/chat/telegram/v1/bindings/b-1/updates',
            connected_at: '2026-12-22T10:00:00+00:00',
        };

        /** The chat service's error answer: one item with its code. */
        const refusal = (status: number, code: string) =>
            throwError(
                () =>
                    new HttpErrorResponse({
                        status,
                        error: {
                            type: status < 500 ? 'client_error' : 'server_error',
                            errors: [{ code, detail: code, attr: null, context: null }],
                        },
                    })
            );

        /** What the user sees of the open tab: on the Integration tab, the mode pane shown, not the hidden one. */
        function openArea(): HTMLElement {
            const tab = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
                '.bindings-dialog__tab:not([hidden])'
            );
            if (!tab) throw new Error('No open tab');
            return tab.querySelector<HTMLElement>('.bindings-dialog__mode:not([hidden])') ?? tab;
        }

        /** The open area: its text (a copy field's value is text in it, masked or not) and the values its inputs hold. */
        function shownInTab(): string {
            const area = openArea();
            const values = Array.from(area.querySelectorAll<HTMLInputElement>('input')).map((input) => input.value);
            return [area.textContent?.replace(/\s+/g, ' ') ?? '', ...values].join(' ');
        }

        function tabButton(label: string): HTMLButtonElement | undefined {
            return Array.from(openArea().querySelectorAll<HTMLButtonElement>('button')).find(
                (candidate) => candidate.textContent?.trim() === label
            );
        }

        function clickInTab(label: string): void {
            const button = tabButton(label);
            if (!button) throw new Error(`No ${label} button in the open tab`);
            button.click();
            fixture.detectChanges();
        }

        function footerButton(label: string): HTMLButtonElement | undefined {
            return Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('footer button')
            ).find((candidate) => candidate.textContent?.trim() === label);
        }

        function senderRows(): HTMLInputElement[] {
            return Array.from(openArea().querySelectorAll<HTMLInputElement>('app-string-list input'));
        }

        /** The "Connect through" switch's options. */
        function modeOptions(): HTMLButtonElement[] {
            return Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                    '[role="group"][aria-label="Connect through"] button[aria-pressed]'
                )
            );
        }

        /** The option the switch shows as picked. */
        function pickedMode(): string | undefined {
            return modeOptions()
                .find((option) => option.getAttribute('aria-pressed') === 'true')
                ?.textContent?.trim();
        }

        function pickMode(label: 'Telegram' | 'Bridge'): void {
            const option = modeOptions().find((candidate) => candidate.textContent?.trim() === label);
            if (!option) throw new Error(`No ${label} option`);
            option.click();
            fixture.detectChanges();
        }

        /** Which mode's pane the Integration tab shows: Telegram's connection, or the bridge's endpoint and key. */
        function shownMode(): 'Telegram' | 'Bridge' | 'none' {
            const area = openArea();
            if (area.querySelector('app-chat-telegram-connection')) return 'Telegram';
            return area.textContent?.includes('Messages endpoint') ? 'Bridge' : 'none';
        }

        function openIntegration(edited: ChatBinding): ChatBindingsDialogComponent {
            const component = open(edited);
            showTab('Integration');
            return component;
        }

        /** The Integration tab in Bridge mode; a desk with nothing of either mode in use switches without a confirm. */
        function openBotApi(edited: ChatBinding): ChatBindingsDialogComponent {
            const component = openIntegration(edited);
            pickMode('Bridge');
            return component;
        }

        function confirmMock() {
            return vi.mocked(TestBed.inject(ConfirmationDialogService).confirm);
        }

        const BOT_SECRET = { id: 7, name: 'Support bot token', tail: 'DdQo' };

        /** Answers what the dialog asked of the secrets API so far: one live secret, none in the recycle bin. */
        function answerSecretsLoad(): void {
            const http = TestBed.inject(HttpTestingController);
            for (const request of http.match((candidate) => candidate.url === `${API_URL}secrets/`)) {
                request.flush({ count: 1, results: [BOT_SECRET] });
            }
            for (const request of http.match((candidate) => candidate.url === `${API_URL}secrets/recycle-bin/`)) {
                request.flush({ count: 0, results: [] });
            }
            fixture.detectChanges();
        }

        /** Selects the secret holding the bot token in the Telegram tab's select, the only list the tab opens. */
        function selectBotSecret(): void {
            const field = (): HTMLButtonElement => {
                const select = openArea().querySelector<HTMLButtonElement>('button[aria-expanded]');
                if (!select) throw new Error('No secret select for the bot token');
                return select;
            };
            answerSecretsLoad();
            field().click();
            fixture.detectChanges();
            answerSecretsLoad();
            const list = document.getElementById(field().getAttribute('aria-controls') ?? '');
            const option = Array.from(list?.querySelectorAll('button') ?? []).find((candidate) =>
                candidate.textContent?.includes(BOT_SECRET.name)
            );
            if (!option) throw new Error(`${BOT_SECRET.name} is not offered`);
            option.click();
            fixture.detectChanges();
        }

        function closedWith(): ChatBinding | undefined {
            clickButton('Cancel');
            return vi.mocked(TestBed.inject(DialogRef).close).mock.lastCall?.[0] as ChatBinding | undefined;
        }

        it.each([
            { desk: 'connected to Telegram', overrides: { telegram: CONNECTION }, mode: 'Telegram' },
            { desk: 'with a bot key', overrides: { bot_api_enabled: true }, mode: 'Bridge' },
            {
                desk: 'with a delivery URL only',
                overrides: { delivery_url: 'https://bot.example.com/hook' },
                mode: 'Bridge',
            },
            { desk: 'with neither in use', overrides: {}, mode: 'Telegram' },
        ] as const)('opens a desk $desk in $mode mode', ({ overrides, mode }) => {
            openIntegration(binding(overrides));
            expect(pickedMode()).toBe(mode);
            expect(shownMode()).toBe(mode);
        });

        it('switches between the modes without a confirm while neither is in use', () => {
            openIntegration(binding({}));

            pickMode('Bridge');
            expect(shownMode()).toBe('Bridge');
            pickMode('Telegram');
            expect(shownMode()).toBe('Telegram');

            open(binding({ delivery_url: 'https://bot.example.com/hook' }));
            showTab('Integration');
            pickMode('Telegram');
            expect(shownMode()).toBe('Telegram');

            expect(confirmMock()).not.toHaveBeenCalled();
            expect(chatApi.disconnectTelegram).not.toHaveBeenCalled();
            expect(chatApi.deleteBotKey).not.toHaveBeenCalled();
        });

        describe('picking Bridge while Telegram is connected', () => {
            it('disconnects the named bot after a confirm, shows the bridge and hands the desk to the opener', () => {
                confirmMock().mockReturnValue(of(true));
                chatApi.disconnectTelegram.mockReturnValue(of(undefined));
                openIntegration(binding({ telegram: CONNECTION }));

                pickMode('Bridge');

                expect(confirmMock()).toHaveBeenCalledTimes(1);
                expect(confirmMock().mock.lastCall?.[0].message).toContain('@desk_bot');
                expect(chatApi.disconnectTelegram).toHaveBeenCalledExactlyOnceWith('b-1');
                expect(pickedMode()).toBe('Bridge');
                expect(shownMode()).toBe('Bridge');
                expect(closedWith()).toEqual(expect.objectContaining({ id: 'b-1', telegram: null }));
            });

            it('keeps Telegram, sending nothing, when the user cancels', () => {
                confirmMock().mockReturnValue(of(false));
                openIntegration(binding({ telegram: CONNECTION }));

                pickMode('Bridge');

                expect(chatApi.disconnectTelegram).not.toHaveBeenCalled();
                expect(pickedMode()).toBe('Telegram');
                expect(shownMode()).toBe('Telegram');
                expect(closedWith()).toBeUndefined();
            });

            it.each([
                {
                    failure: 'another change in progress',
                    reply: () => refusal(409, 'telegram_change_in_progress'),
                    callout: true,
                    toast: false,
                },
                {
                    failure: 'any other error',
                    reply: () => refusal(503, 'telegram_unavailable'),
                    callout: false,
                    toast: true,
                },
            ])('keeps Telegram when the disconnect fails with $failure', ({ reply, callout, toast }) => {
                const toastService = TestBed.inject(ToastService);
                confirmMock().mockReturnValue(of(true));
                chatApi.disconnectTelegram.mockReturnValue(reply());
                openIntegration(binding({ telegram: CONNECTION }));

                pickMode('Bridge');

                expect(pickedMode()).toBe('Telegram');
                expect(shownMode()).toBe('Telegram');
                expect(shownInTab()).toContain('@desk_bot');
                const callouts = Array.from(openArea().querySelectorAll('app-hint-message')).map(
                    (hint) => hint.textContent ?? ''
                );
                expect(callouts.some((hint) => /in progress/i.test(hint))).toBe(callout);
                expect(vi.mocked(toastService.error).mock.calls.length > 0).toBe(toast);
                expect(closedWith()).toBeUndefined();
            });
        });

        describe('picking Telegram while the desk has a bot key', () => {
            it('removes the key after a confirm and shows Telegram, ready to connect', () => {
                confirmMock().mockReturnValue(of(true));
                chatApi.deleteBotKey.mockReturnValue(of(undefined));
                openIntegration(binding({ bot_api_enabled: true }));

                pickMode('Telegram');

                expect(confirmMock()).toHaveBeenCalledTimes(1);
                expect(chatApi.deleteBotKey).toHaveBeenCalledExactlyOnceWith('b-1');
                expect(pickedMode()).toBe('Telegram');
                expect(shownMode()).toBe('Telegram');
                // A desk with a bot key cannot connect Telegram: with the key gone, Connect takes a selected secret.
                selectBotSecret();
                expect(tabButton('Connect')?.disabled).toBe(false);
                expect(closedWith()).toEqual(expect.objectContaining({ id: 'b-1', bot_api_enabled: false }));
            });

            it.each([
                { outcome: 'the user cancels', confirmed: false, reply: () => of(undefined), toast: false },
                {
                    outcome: 'the removal fails',
                    confirmed: true,
                    reply: () => throwError(() => new HttpErrorResponse({ status: 500 })),
                    toast: true,
                },
            ])('keeps the bridge and its key when $outcome', ({ confirmed, reply, toast }) => {
                const toastService = TestBed.inject(ToastService);
                confirmMock().mockReturnValue(of(confirmed));
                chatApi.deleteBotKey.mockReturnValue(reply());
                openIntegration(binding({ bot_api_enabled: true }));

                pickMode('Telegram');

                expect(pickedMode()).toBe('Bridge');
                expect(shownMode()).toBe('Bridge');
                expect(tabButton('Turn off bot API')).toBeDefined();
                expect(vi.mocked(toastService.error).mock.calls.length > 0).toBe(toast);
                expect(closedWith()).toBeUndefined();
            });
        });

        it.each([
            {
                switchTo: 'Bridge',
                desk: () => binding({ telegram: CONNECTION }),
                turnOff: () => chatApi.disconnectTelegram.mockReturnValue(of(undefined)),
            },
            {
                switchTo: 'Telegram',
                desk: () => binding({ bot_api_enabled: true }),
                turnOff: () => chatApi.deleteBotKey.mockReturnValue(of(undefined)),
            },
        ] as const)(
            'keeps unsaved edits of other tabs through a switch to $switchTo, and Save sends them',
            ({ switchTo, desk, turnOff }) => {
                confirmMock().mockReturnValue(of(true));
                turnOff();
                chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
                open(desk());
                typeNumber('max_turns', 100);
                showTab('Integration');

                pickMode(switchTo);
                expect(shownMode()).toBe(switchTo);
                clickSave();

                expect(chatApi.updateBinding).toHaveBeenCalledExactlyOnceWith('b-1', { max_turns: 100 });
            }
        );

        it('shows the bridge when Save is blocked by one of its fields while Telegram mode is shown', () => {
            openBotApi(binding({}));
            clickInTab('Only these addresses');
            pickMode('Telegram');
            showTab('General');

            clickSave();

            expect(chatApi.updateBinding).not.toHaveBeenCalled();
            expect(pickedMode()).toBe('Bridge');
            expect(shownMode()).toBe('Bridge');
            expect(shownInTab()).toMatch(/at least one address/i);
        });

        /** The copy field of the new bot key, on the tab or on the view that replaces the form after a save. */
        function botKeyField(): HTMLElement {
            const field = Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('app-copy-field')
            ).find((candidate) => candidate.textContent?.includes('Bot key (shown once)'));
            if (!field) throw new Error('No bot key shown');
            return field;
        }

        function botKeyCopyButton(): HTMLButtonElement {
            return botKeyField().querySelector<HTMLButtonElement>('app-button button')!;
        }

        /** Clicks Copy on the shown bot key and returns what went to the clipboard. */
        function copyBotKey(): string | undefined {
            clipboard.copy.mockClear();
            botKeyCopyButton().click();
            fixture.detectChanges();
            return clipboard.copy.mock.lastCall?.[0];
        }

        function revealBotKey(): void {
            botKeyField().querySelector<HTMLButtonElement>('[aria-label="Show value"]')!.click();
            fixture.detectChanges();
        }

        /** Clicks a key button with the focus on it, as a keyboard user does. */
        function pressInTab(label: string): void {
            const button = tabButton(label);
            if (!button) throw new Error(`No ${label} button in the open tab`);
            button.focus();
            button.click();
            fixture.detectChanges();
        }

        it("shows the desk's messages endpoint, and creates a key on request that it shows once, masked", () => {
            chatApi.createBotKey.mockReturnValue(of({ bot_key: KEY }));
            openBotApi(binding({}));
            expect(shownInTab()).toContain('http://localhost/chat/server/v1/bindings/b-1/messages');

            clickInTab('Create bot key');

            expect(chatApi.createBotKey).toHaveBeenCalledWith('b-1');
            // Masked on screen, yet Copy hands over the real key.
            expect(shownInTab()).not.toContain(KEY);
            expect(copyBotKey()).toBe(KEY);
        });

        it('rotates or turns off the key only after a confirm, turning off hiding a key still shown', () => {
            const confirm = vi.mocked(TestBed.inject(ConfirmationDialogService).confirm);
            chatApi.createBotKey.mockReturnValue(of({ bot_key: KEY }));
            chatApi.deleteBotKey.mockReturnValue(of(undefined));
            openBotApi(binding({ bot_api_enabled: true }));
            expect(tabButton('Create bot key')).toBeUndefined();

            confirm.mockReturnValue(of(false));
            clickInTab('Rotate bot key');
            clickInTab('Turn off bot API');
            expect(confirm).toHaveBeenCalledTimes(2);
            expect(chatApi.createBotKey).not.toHaveBeenCalled();
            expect(chatApi.deleteBotKey).not.toHaveBeenCalled();

            confirm.mockReturnValue(of(true));
            clickInTab('Rotate bot key');
            expect(chatApi.createBotKey).toHaveBeenCalledWith('b-1');
            revealBotKey();
            expect(shownInTab()).toContain(KEY);

            // The key was unmasked above, so it would still read here if turning off left it on the tab.
            clickInTab('Turn off bot API');
            expect(chatApi.deleteBotKey).toHaveBeenCalledWith('b-1');
            expect(shownInTab()).not.toContain(KEY);
            expect(tabButton('Create bot key')).toBeDefined();
        });

        it('offers no bot key while the desk is connected to Telegram: a desk uses one of them', () => {
            confirmMock().mockReturnValue(of(false));
            openIntegration(binding({ telegram: CONNECTION }));
            expect(tabButton('Create bot key')).toBeUndefined();

            // The bridge, with its key buttons, shows only once Telegram is disconnected.
            pickMode('Bridge');
            expect(tabButton('Create bot key')).toBeUndefined();
            expect(chatApi.createBotKey).not.toHaveBeenCalled();
        });

        it('sends a typed delivery URL and a sender list with Save, the list only with an entry in it', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({})));
            openBotApi(binding({}));
            typeText('delivery_url', 'https://bot.example.com/hook');
            clickSave();
            expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', {
                delivery_url: 'https://bot.example.com/hook',
            });

            chatApi.updateBinding.mockClear();
            openBotApi(binding({}));
            clickInTab('Only these addresses');
            clickSave();
            expect(chatApi.updateBinding).not.toHaveBeenCalled();
            expect(shownInTab()).toMatch(/at least one address/i);

            const row = senderRows()[0];
            row.value = '203.0.113.7';
            row.dispatchEvent(new Event('input'));
            fixture.detectChanges();
            clickSave();
            expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', {
                bot_source_mode: 'list',
                bot_allowed_source_cidrs: ['203.0.113.7'],
            });
        });

        it("shows the server's refusal of the delivery URL under the field and stays open", () => {
            const detail = 'The host resolves to a private address.';
            chatApi.updateBinding.mockReturnValue(
                throwError(
                    () =>
                        new HttpErrorResponse({
                            status: 400,
                            error: {
                                type: 'client_error',
                                errors: [{ code: 'validation_error', detail, attr: 'delivery_url', context: null }],
                            },
                        })
                )
            );
            openBotApi(binding({}));
            typeText('delivery_url', 'https://intranet.example.com/hook');
            clickSave();
            const field = inputOf('delivery_url').closest('.bindings-dialog__field');
            expect(field?.textContent).toContain(detail);
            expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
        });

        // The server clears the delivery status with the key; the answer carries no desk to show that.
        it.each([
            { way: 'Turn off bot API', turnOff: () => clickInTab('Turn off bot API') },
            {
                way: 'a switch to Telegram',
                turnOff: () => {
                    pickMode('Telegram');
                    pickMode('Bridge');
                },
            },
        ])('warns while deliveries fail, with the last error, until $way removes the key', ({ turnOff }) => {
            confirmMock().mockReturnValue(of(true));
            chatApi.deleteBotKey.mockReturnValue(of(undefined));
            openBotApi(
                binding({
                    bot_api_enabled: true,
                    delivery_failing_since: '2026-12-20T10:00:00+00:00',
                    delivery_last_error: 'HTTP 500',
                })
            );
            expect(shownInTab()).toContain('HTTP 500');

            turnOff();

            expect(shownMode()).toBe('Bridge');
            expect(shownInTab()).not.toContain('HTTP 500');
            expect(shownInTab()).not.toMatch(/failing since/i);
            expect(closedWith()).toEqual(
                expect.objectContaining({ bot_api_enabled: false, delivery_failing_since: null })
            );
        });

        it('is read-only without chats:update: no mode switch, no key buttons, nothing to edit', () => {
            permissions.can = (resource, action) => resource === ResourceCode.Chats && action !== ActionCode.Update;
            openIntegration(binding({ bot_api_enabled: true }));
            expect(modeOptions()).toHaveLength(2);
            for (const option of modeOptions()) expect(option.disabled).toBe(true);
            for (const label of ['Create bot key', 'Rotate bot key', 'Turn off bot API']) {
                expect(tabButton(label)).toBeUndefined();
            }
            expect(inputOf('delivery_url').disabled).toBe(true);
            for (const label of ['Any address', 'Only these addresses']) {
                expect(tabButton(label)?.disabled).toBe(true);
            }

            // A disabled switch takes no click: the mode in use stays, and nothing is turned off.
            pickMode('Telegram');
            expect(shownMode()).toBe('Bridge');
            expect(confirmMock()).not.toHaveBeenCalled();

            openIntegration(binding({ delivery_url: 'https://bot.example.com/hook' }));
            expect(tabButton('Create bot key')).toBeUndefined();
        });

        it('keeps a key created before Save on screen after saving, and Done hands the saved desk to the opener', () => {
            const close = vi.mocked(TestBed.inject(DialogRef).close);
            const saved: ChatBindingWithSecret = {
                ...binding({ delivery_url: 'https://bot.example.com/hook', bot_api_enabled: true }),
                identity_secret: null,
            };
            chatApi.createBotKey.mockReturnValue(of({ bot_key: KEY }));
            chatApi.updateBinding.mockReturnValue(of(saved));
            openBotApi(binding({}));
            clickInTab('Create bot key');
            typeText('delivery_url', 'https://bot.example.com/hook');

            clickSave();

            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { delivery_url: 'https://bot.example.com/hook' });
            expect(close).not.toHaveBeenCalled();
            expect(copyBotKey()).toBe(KEY);

            clickButton('Done');
            const result = close.mock.lastCall?.[0] as ChatBinding;
            expect(result).toEqual(
                expect.objectContaining({ delivery_url: 'https://bot.example.com/hook', bot_api_enabled: true })
            );
            expect('identity_secret' in result).toBe(false);
        });

        it('closes on Save with the saved desk when no key is shown', () => {
            const close = vi.mocked(TestBed.inject(DialogRef).close);
            chatApi.updateBinding.mockReturnValue(of(binding({ delivery_url: 'https://bot.example.com/hook' })));
            openBotApi(binding({ bot_api_enabled: true }));
            typeText('delivery_url', 'https://bot.example.com/hook');

            clickSave();

            expect(close).toHaveBeenLastCalledWith(
                expect.objectContaining({ delivery_url: 'https://bot.example.com/hook' })
            );
        });

        it.each([
            { action: 'Create bot key', enabled: false },
            { action: 'Rotate bot key', enabled: true },
        ])('puts the focus on the new key\'s Copy after "$action"', async ({ action, enabled }) => {
            vi.mocked(TestBed.inject(ConfirmationDialogService).confirm).mockReturnValue(of(true));
            chatApi.createBotKey.mockReturnValue(of({ bot_key: KEY }));
            openBotApi(binding({ bot_api_enabled: enabled }));

            pressInTab(action);
            await fixture.whenStable();

            expect(document.activeElement).toBe(botKeyCopyButton());
        });

        it('puts the focus on "Create bot key" after turning the bot API off', async () => {
            vi.mocked(TestBed.inject(ConfirmationDialogService).confirm).mockReturnValue(of(true));
            chatApi.deleteBotKey.mockReturnValue(of(undefined));
            openBotApi(binding({ bot_api_enabled: true }));

            pressInTab('Turn off bot API');
            await fixture.whenStable();

            expect(document.activeElement).toBe(tabButton('Create bot key'));
        });

        it.each(['bot_allowed_source_cidrs', 'bot_source_mode'])(
            "shows the server's refusal on %s under Allowed senders, in the Bridge mode, until the senders are edited",
            (attr) => {
                const detail = 'Not an IP address or network: 10.0.0.300.';
                chatApi.updateBinding.mockReturnValueOnce(
                    throwError(
                        () =>
                            new HttpErrorResponse({
                                status: 400,
                                error: {
                                    type: 'client_error',
                                    errors: [{ code: 'validation_error', detail, attr, context: null }],
                                },
                            })
                    )
                );
                chatApi.updateBinding.mockReturnValue(of(binding({})));
                openBotApi(binding({ bot_source_mode: 'list', bot_allowed_source_cidrs: ['203.0.113.0/24'] }));
                const row = senderRows()[0];
                row.value = '203.0.113.7';
                row.dispatchEvent(new Event('input'));
                fixture.detectChanges();
                showTab('General');

                clickSave();

                const senders = (): string =>
                    (fixture.nativeElement as HTMLElement).querySelector(
                        '.bindings-dialog__tab:not([hidden]) app-allowed-senders-field'
                    )?.textContent ?? '';
                expect(senders()).toContain(detail);
                expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();

                const edited = senderRows()[0];
                edited.value = '203.0.113.8';
                edited.dispatchEvent(new Event('input'));
                fixture.detectChanges();
                expect(senders()).not.toContain(detail);

                clickSave();
                expect(chatApi.updateBinding).toHaveBeenLastCalledWith('b-1', {
                    bot_source_mode: 'list',
                    bot_allowed_source_cidrs: ['203.0.113.8'],
                });
            }
        );

        describe('while the public key, a bot key or Telegram changes', () => {
            const closeButton = (): HTMLButtonElement =>
                (fixture.nativeElement as HTMLElement).querySelector('[data-test="dialog-shell-close-button"] button')!;
            const fakeDialogRef = (): FakeDialogRef => TestBed.inject(DialogRef) as unknown as FakeDialogRef;

            it.each([
                {
                    action: 'Rotate key',
                    open: () => openIntegration(binding({})),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.rotateKey.mockReturnValue(reply$);
                        clickButton('Rotate key');
                    },
                    answer: binding({ public_key: 'pk-2' }),
                    issues: false,
                    carries: { public_key: 'pk-2' },
                },
                {
                    action: 'Create bot key',
                    open: () => openBotApi(binding({})),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.createBotKey.mockReturnValue(reply$);
                        clickInTab('Create bot key');
                    },
                    answer: { bot_key: KEY },
                    issues: true,
                },
                {
                    action: 'Rotate bot key',
                    open: () => openBotApi(binding({ bot_api_enabled: true })),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.createBotKey.mockReturnValue(reply$);
                        clickInTab('Rotate bot key');
                    },
                    answer: { bot_key: KEY },
                    issues: true,
                },
                {
                    action: 'Turn off bot API',
                    open: () => openBotApi(binding({ bot_api_enabled: true })),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.deleteBotKey.mockReturnValue(reply$);
                        clickInTab('Turn off bot API');
                    },
                    answer: undefined,
                    issues: false,
                },
                {
                    action: "Telegram's Connect",
                    open: () => openIntegration(binding({})),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.connectTelegram.mockReturnValue(reply$);
                        selectBotSecret();
                        clickInTab('Connect');
                    },
                    answer: binding({ telegram: CONNECTION }),
                    issues: false,
                },
                {
                    action: "Telegram's Disconnect",
                    open: () => openIntegration(binding({ telegram: CONNECTION })),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.disconnectTelegram.mockReturnValue(reply$);
                        clickInTab('Disconnect');
                    },
                    answer: undefined,
                    issues: false,
                },
                {
                    action: "Telegram's Register",
                    open: () => {
                        chatApi.getTelegramWebhook.mockReturnValueOnce(
                            of(webhookPointingHere({ url: '', points_here: false }))
                        );
                        return openIntegration(binding({ telegram: CONNECTION }));
                    },
                    start: (reply$: Subject<unknown>) => {
                        chatApi.reconnectTelegramWebhook.mockReturnValue(reply$);
                        clickInTab('Register');
                    },
                    answer: binding({ telegram: CONNECTION, updated_at: 'reconnected' }),
                    issues: false,
                    carries: { updated_at: 'reconnected' },
                },
            ])(
                'neither saves nor closes while $action runs, and does once it ends',
                ({ open: openDesk, start, answer, issues, carries }) => {
                    const close = vi.mocked(TestBed.inject(DialogRef).close);
                    const reply$ = new Subject<unknown>();
                    confirmMock().mockReturnValue(of(true));
                    chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
                    const component = openDesk();
                    typeNumber('max_turns', 100);

                    start(reply$);

                    expect(footerButton('Save')?.disabled).toBe(true);
                    expect(footerButton('Cancel')?.disabled).toBe(true);
                    expect(footerButton('Rotate key')?.disabled).toBe(true);
                    expect(closeButton().disabled).toBe(true);
                    // Enter in a field submits the form; the opener's code may call close().
                    (fixture.nativeElement as HTMLElement).querySelector('form')!.dispatchEvent(new Event('submit'));
                    component.close();
                    closeButton().click();
                    pressEscape(fakeDialogRef());
                    clickBackdrop(fakeDialogRef());
                    fixture.detectChanges();
                    expect(chatApi.updateBinding).not.toHaveBeenCalled();
                    expect(close).not.toHaveBeenCalled();

                    reply$.next(answer);
                    reply$.complete();
                    fixture.detectChanges();

                    if (issues) expect(copyBotKey()).toBe(KEY);
                    expect(footerButton('Save')?.disabled).toBe(false);
                    pressEscape(fakeDialogRef());
                    expect(close).toHaveBeenCalledTimes(1);
                    if (carries) expect(closeResults(close)).toEqual([expect.objectContaining(carries)]);
                    clickButton('Cancel');
                    expect(close).toHaveBeenCalledTimes(2);
                    if (carries) expect(close.mock.lastCall?.[0]).toEqual(expect.objectContaining(carries));
                }
            );

            it('saves and closes again once the server refuses Rotate key, handing the opener no new key', () => {
                const close = vi.mocked(TestBed.inject(DialogRef).close);
                const reply$ = new Subject<ChatBinding>();
                confirmMock().mockReturnValue(of(true));
                chatApi.rotateKey.mockReturnValue(reply$);
                openIntegration(binding({}));
                clickButton('Rotate key');
                expect(footerButton('Save')?.disabled).toBe(true);
                pressEscape(fakeDialogRef());
                expect(close).not.toHaveBeenCalled();

                reply$.error(new HttpErrorResponse({ status: 500 }));
                fixture.detectChanges();

                expect(footerButton('Save')?.disabled).toBe(false);
                expect(footerButton('Rotate key')?.disabled).toBe(false);
                clickBackdrop(fakeDialogRef());
                expect(closeResults(close)).toEqual([undefined]);
                clickButton('Cancel');
                expect(closeResults(close)).toEqual([undefined, undefined]);
            });

            // Enter in a field submits the form: while busy, an invalid form is left as it is.
            it('leaves an invalid form untouched on Enter while Rotate key runs, and checks it once the key changed', () => {
                const reply$ = new Subject<ChatBinding>();
                confirmMock().mockReturnValue(of(true));
                chatApi.rotateKey.mockReturnValue(reply$);
                openIntegration(binding({}));
                typeText('name', '');
                const submitForm = (): void => {
                    (fixture.nativeElement as HTMLElement).querySelector('form')!.dispatchEvent(new Event('submit'));
                    fixture.detectChanges();
                };
                const nameError = (): Element | null | undefined =>
                    inputOf('name')
                        .closest('.bindings-dialog__field')
                        ?.querySelector('app-validation-errors .validation-errors__item');
                clickButton('Rotate key');

                submitForm();

                expect(shownMode()).toBe('Telegram');
                expect(nameError()).toBeNull();
                expect(chatApi.updateBinding).not.toHaveBeenCalled();

                reply$.next(binding({ public_key: 'pk-2' }));
                reply$.complete();
                fixture.detectChanges();
                submitForm();

                expect(shownMode()).toBe('none');
                expect(nameError()).not.toBeNull();
                expect(chatApi.updateBinding).not.toHaveBeenCalled();
            });
        });

        // A key or Telegram change answered meanwhile would race the save: the desk saved and the one shown would differ.
        describe('while a save runs', () => {
            it.each([
                {
                    keys: 'no key yet',
                    desk: {},
                    buttons: ['Create bot key'],
                    request: 'createBotKey',
                    tryAnyway: (dialog: ChatBindingsDialogComponent) => dialog.createBotKey(),
                },
                {
                    keys: 'a key',
                    desk: { bot_api_enabled: true },
                    buttons: ['Rotate bot key', 'Turn off bot API'],
                    request: 'deleteBotKey',
                    tryAnyway: (dialog: ChatBindingsDialogComponent) => dialog.turnOffBotApi(),
                },
            ] as const)('offers no key change, on a desk with $keys', ({ desk, buttons, request, tryAnyway }) => {
                confirmMock().mockReturnValue(of(true));
                chatApi.deleteBotKey.mockReturnValue(of(undefined));
                chatApi.updateBinding.mockReturnValue(new Subject<ChatBinding>());
                const component = openBotApi(binding(desk));
                for (const label of buttons) expect(tabButton(label)?.disabled).toBe(false);
                typeNumber('max_turns', 100);

                clickSave();

                for (const label of buttons) expect(tabButton(label)?.disabled).toBe(true);
                tryAnyway(component);
                fixture.detectChanges();
                expect(chatApi[request]).not.toHaveBeenCalled();
            });

            it.each([
                { way: 'Turn off bot API', ask: () => clickInTab('Turn off bot API') },
                { way: 'a switch to Telegram', ask: () => pickMode('Telegram') },
            ])('keeps the bot key when the save starts while $way asks to confirm', ({ ask }) => {
                const answer$ = new Subject<boolean>();
                confirmMock().mockReturnValue(answer$);
                chatApi.deleteBotKey.mockReturnValue(of(undefined));
                chatApi.updateBinding.mockReturnValue(new Subject<ChatBinding>());
                openBotApi(binding({ bot_api_enabled: true }));
                typeNumber('max_turns', 100);
                ask();

                clickSave();
                expect(chatApi.updateBinding).toHaveBeenCalledTimes(1);
                answer$.next(true);
                answer$.complete();
                fixture.detectChanges();

                expect(chatApi.deleteBotKey).not.toHaveBeenCalled();
                expect(shownMode()).toBe('Bridge');
                expect(tabButton('Turn off bot API')).toBeDefined();
            });

            it('offers no public key rotation until the save ends', () => {
                const save$ = new Subject<ChatBinding>();
                confirmMock().mockReturnValue(of(true));
                chatApi.rotateKey.mockReturnValue(of(binding({ public_key: 'pk-2' })));
                chatApi.updateBinding.mockReturnValue(save$);
                const component = openIntegration(binding({}));
                typeNumber('max_turns', 100);

                clickSave();

                expect(footerButton('Rotate key')?.disabled).toBe(true);
                component.rotateKey();
                fixture.detectChanges();
                expect(confirmMock()).not.toHaveBeenCalled();
                expect(chatApi.rotateKey).not.toHaveBeenCalled();

                save$.error(new HttpErrorResponse({ status: 500 }));
                fixture.detectChanges();
                expect(footerButton('Rotate key')?.disabled).toBe(false);
            });

            it('keeps the public key when the save starts while Rotate key asks to confirm', () => {
                const answer$ = new Subject<boolean>();
                confirmMock().mockReturnValue(answer$);
                chatApi.rotateKey.mockReturnValue(of(binding({ public_key: 'pk-2' })));
                chatApi.updateBinding.mockReturnValue(new Subject<ChatBinding>());
                openIntegration(binding({}));
                typeNumber('max_turns', 100);
                clickButton('Rotate key');

                clickSave();
                expect(chatApi.updateBinding).toHaveBeenCalledTimes(1);
                answer$.next(true);
                answer$.complete();
                fixture.detectChanges();

                expect(chatApi.rotateKey).not.toHaveBeenCalled();
            });

            it('offers no Telegram change until the save ends', () => {
                const save$ = new Subject<ChatBinding>();
                chatApi.updateBinding.mockReturnValue(save$);
                openIntegration(binding({ telegram: CONNECTION }));
                typeNumber('max_turns', 100);

                clickSave();

                expect(tabButton('Change token')?.disabled).toBe(true);
                expect(tabButton('Disconnect')?.disabled).toBe(true);

                save$.error(new HttpErrorResponse({ status: 500 }));
                fixture.detectChanges();

                expect(tabButton('Change token')?.disabled).toBe(false);
                expect(tabButton('Disconnect')?.disabled).toBe(false);
            });
        });

        describe('an action outside Save answered with fields another admin changed since the dialog opened', () => {
            const CHANGED_ELSEWHERE = { name: 'Renamed elsewhere', handback_message: 'Changed elsewhere.' };
            const NEW_CONNECTION = { ...CONNECTION, bot_username: 'new_desk_bot' };

            const actions = [
                {
                    action: 'Rotate key',
                    desk: {},
                    act: () => {
                        confirmMock().mockReturnValue(of(true));
                        chatApi.rotateKey.mockReturnValue(of(binding({ ...CHANGED_ELSEWHERE, public_key: 'pk-2' })));
                        clickButton('Rotate key');
                    },
                    shows: null,
                    hides: null,
                    carries: { public_key: 'pk-2' },
                },
                {
                    action: 'Connect to Telegram',
                    desk: {},
                    act: () => {
                        chatApi.connectTelegram.mockReturnValue(
                            of(binding({ ...CHANGED_ELSEWHERE, telegram: NEW_CONNECTION }))
                        );
                        selectBotSecret();
                        clickInTab('Connect');
                    },
                    shows: '@new_desk_bot',
                    hides: null,
                    carries: { telegram: NEW_CONNECTION },
                },
                {
                    action: 'Change token of a refused bot',
                    desk: {
                        telegram: CONNECTION,
                        delivery_failing_since: '2026-12-22T10:00:00+00:00',
                        delivery_last_error: 'telegram_token_rejected',
                    },
                    act: () => {
                        chatApi.connectTelegram.mockReturnValue(
                            of(binding({ ...CHANGED_ELSEWHERE, telegram: NEW_CONNECTION }))
                        );
                        clickInTab('Change token');
                        selectBotSecret();
                        clickInTab('Save token');
                    },
                    shows: '@new_desk_bot',
                    hides: /rejected the bot token/i,
                    carries: { telegram: NEW_CONNECTION, delivery_failing_since: null },
                },
            ];

            it.each(
                actions.flatMap((row) => [
                    { ...row, edits: 'max_turns', patch: { max_turns: 100 } },
                    { ...row, edits: 'nothing', patch: {} },
                ])
            )(
                '$action: shows its result, and Save then sends only what was edited ($edits)',
                ({ desk, act, shows, hides, carries, edits, patch }) => {
                    chatApi.updateBinding.mockReturnValue(of(binding({})));
                    openIntegration(binding(desk));

                    act();

                    if (shows) expect(shownInTab()).toContain(shows);
                    if (hides) expect(shownInTab()).not.toMatch(hides);
                    expect(closedWith()).toEqual(expect.objectContaining(carries));
                    if (edits === 'max_turns') typeNumber('max_turns', 100);
                    clickSave();
                    expect(chatApi.updateBinding).toHaveBeenCalledExactlyOnceWith('b-1', patch);
                }
            );
        });

        describe('the "Connect through" switch while a request of either mode runs', () => {
            /** Whether each option of the switch is disabled, Telegram's first. */
            const switchDisabled = (): boolean[] => modeOptions().map((option) => option.disabled);

            it.each([
                { action: 'Create bot key', desk: {}, request: 'createBotKey', answer: { bot_key: KEY } },
                {
                    action: 'Rotate bot key',
                    desk: { bot_api_enabled: true },
                    request: 'createBotKey',
                    answer: { bot_key: KEY },
                },
                {
                    action: 'Turn off bot API',
                    desk: { bot_api_enabled: true },
                    request: 'deleteBotKey',
                    answer: undefined,
                },
            ] as const)(
                'is disabled while $action runs, and enabled once it ends',
                ({ action, desk, request, answer }) => {
                    const reply$ = new Subject<unknown>();
                    confirmMock().mockReturnValue(of(true));
                    chatApi[request].mockReturnValue(reply$);
                    openBotApi(binding(desk));
                    expect(switchDisabled()).toEqual([false, false]);

                    clickInTab(action);
                    expect(switchDisabled()).toEqual([true, true]);

                    reply$.next(answer);
                    reply$.complete();
                    fixture.detectChanges();
                    expect(switchDisabled()).toEqual([false, false]);
                }
            );

            it.each([
                {
                    action: 'Rotate key',
                    desk: () => binding({}),
                    start: (reply$: Subject<unknown>) => {
                        confirmMock().mockReturnValue(of(true));
                        chatApi.rotateKey.mockReturnValue(reply$);
                        clickButton('Rotate key');
                    },
                    answer: binding({ public_key: 'pk-2' }),
                },
                {
                    action: "Telegram's Connect",
                    desk: () => binding({}),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.connectTelegram.mockReturnValue(reply$);
                        selectBotSecret();
                        clickInTab('Connect');
                    },
                    answer: binding({ telegram: CONNECTION }),
                },
                {
                    action: "Telegram's Replace",
                    desk: () => binding({}),
                    start: (reply$: Subject<unknown>) => {
                        chatApi.connectTelegram.mockReturnValueOnce(
                            throwError(
                                () =>
                                    new HttpErrorResponse({
                                        status: 409,
                                        error: {
                                            type: 'client_error',
                                            errors: [
                                                {
                                                    code: 'telegram_webhook_conflict',
                                                    detail: 'telegram_webhook_conflict',
                                                    attr: null,
                                                    context: { current_url: 'https://other.example.com/hook' },
                                                },
                                            ],
                                        },
                                    })
                            )
                        );
                        chatApi.connectTelegram.mockReturnValue(reply$);
                        selectBotSecret();
                        clickInTab('Connect');
                        expect(switchDisabled()).toEqual([false, false]);
                        clickInTab('Replace');
                    },
                    answer: binding({ telegram: CONNECTION }),
                },
                {
                    action: "Telegram's Disconnect",
                    desk: () => binding({ telegram: CONNECTION }),
                    start: (reply$: Subject<unknown>) => {
                        confirmMock().mockReturnValue(of(true));
                        chatApi.disconnectTelegram.mockReturnValue(reply$);
                        clickInTab('Disconnect');
                    },
                    answer: undefined,
                },
            ])('is disabled while $action runs, and enabled once it ends', ({ desk, start, answer }) => {
                const reply$ = new Subject<unknown>();
                openIntegration(desk());
                expect(switchDisabled()).toEqual([false, false]);

                start(reply$);
                expect(switchDisabled()).toEqual([true, true]);

                reply$.next(answer);
                reply$.complete();
                fixture.detectChanges();
                expect(switchDisabled()).toEqual([false, false]);
            });

            it.each([
                { outcome: 'succeeds', end: (save$: Subject<ChatBinding>) => save$.next(binding({ max_turns: 100 })) },
                {
                    outcome: 'fails',
                    end: (save$: Subject<ChatBinding>) => save$.error(new HttpErrorResponse({ status: 500 })),
                },
            ])('is disabled while a save runs, and enabled once it $outcome', ({ end }) => {
                const save$ = new Subject<ChatBinding>();
                chatApi.updateBinding.mockReturnValue(save$);
                openIntegration(binding({}));
                typeNumber('max_turns', 100);

                clickSave();
                expect(switchDisabled()).toEqual([true, true]);

                end(save$);
                fixture.detectChanges();
                expect(switchDisabled()).toEqual([false, false]);
            });

            it('stays enabled while the switch asks to confirm, and ignores another pick until answered', () => {
                const answer$ = new Subject<boolean>();
                confirmMock().mockReturnValue(answer$);
                chatApi.disconnectTelegram.mockReturnValue(of(undefined));
                openIntegration(binding({ telegram: CONNECTION }));

                pickMode('Bridge');
                expect(switchDisabled()).toEqual([false, false]);
                pickMode('Bridge');
                expect(confirmMock()).toHaveBeenCalledTimes(1);

                answer$.next(true);
                answer$.complete();
                fixture.detectChanges();
                expect(chatApi.disconnectTelegram).toHaveBeenCalledExactlyOnceWith('b-1');
                expect(shownMode()).toBe('Bridge');
            });
        });

        // The switch is disabled while the turn-off runs, so a browser drops the focus from it to the page.
        it.each([
            {
                outcome: 'the user cancels the switch to Bridge',
                desk: () => binding({ telegram: CONNECTION }),
                picked: 'Bridge',
                kept: 'Telegram',
                arrange: () => confirmMock().mockReturnValue(of(false)),
                fail: undefined,
            },
            {
                outcome: 'the bot key removal fails',
                desk: () => binding({ bot_api_enabled: true }),
                picked: 'Telegram',
                kept: 'Bridge',
                arrange: (reply$: Subject<unknown>) => {
                    confirmMock().mockReturnValue(of(true));
                    chatApi.deleteBotKey.mockReturnValue(reply$);
                },
                fail: (reply$: Subject<unknown>) => reply$.error(new HttpErrorResponse({ status: 500 })),
            },
            {
                outcome: 'the Telegram disconnect fails',
                desk: () => binding({ telegram: CONNECTION }),
                picked: 'Bridge',
                kept: 'Telegram',
                arrange: (reply$: Subject<unknown>) => {
                    confirmMock().mockReturnValue(of(true));
                    chatApi.disconnectTelegram.mockReturnValue(reply$);
                },
                fail: (reply$: Subject<unknown>) => reply$.error(new HttpErrorResponse({ status: 503 })),
            },
        ] as const)(
            'keeps the mode and puts the focus on the picked option when $outcome',
            async ({ desk, picked, kept, arrange, fail }) => {
                const reply$ = new Subject<unknown>();
                arrange(reply$);
                openIntegration(desk());
                const option = modeOptions().find((candidate) => candidate.textContent?.trim() === picked);
                if (!option) throw new Error(`No ${picked} option`);

                option.focus();
                option.click();
                // Before the redraw disables it: jsdom keeps the focus on a disabled button, a browser does not.
                if (fail) option.blur();
                fixture.detectChanges();
                if (fail) {
                    fail(reply$);
                    fixture.detectChanges();
                }
                await fixture.whenStable();

                expect(pickedMode()).toBe(kept);
                expect(shownMode()).toBe(kept);
                expect(document.activeElement).toBe(option);
            }
        );
    });
});
