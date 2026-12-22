import { Clipboard } from '@angular/cdk/clipboard';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { FlowsApiService } from '../../../flows/services/flows-api.service';
import {
    CHAT_BINDING_DEFAULTS,
    ChatBinding,
    ChatBindingLimits,
    ChatBindingWithSecret,
    ChatContractCheck,
    ChatContractMissing,
} from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatBindingsDialogComponent, ChatBindingsDialogData } from './chat-bindings-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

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
    };
    const clipboard = { copy: vi.fn<(text: string) => boolean>(() => true) };
    const permissions: { can: (resource: ResourceCode, action?: ActionCode) => boolean } = {
        can: (resource) => resource === ResourceCode.Chats,
    };
    const everyChatsAction = permissions.can;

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
        TestBed.configureTestingModule({
            imports: [ChatBindingsDialogComponent],
            providers: [
                { provide: ChatApiService, useValue: chatApi },
                { provide: FlowsApiService, useValue: { getGraphsLight: () => of([{ id: 5, name: 'Support flow' }]) } },
                { provide: DialogRef, useValue: { close: vi.fn() } },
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
        permissions.can = everyChatsAction;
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

    describe('the Bot API tab', () => {
        const KEY = 'cbk_once-only-secret';

        /** The open tab: its text (a copy field's value is text in it, masked or not) and the values its inputs hold. */
        function shownInTab(): string {
            const tab = (fixture.nativeElement as HTMLElement).querySelector('.bindings-dialog__tab:not([hidden])');
            if (!tab) throw new Error('No open tab');
            const values = Array.from(tab.querySelectorAll<HTMLInputElement>('input')).map((input) => input.value);
            return [tab.textContent?.replace(/\s+/g, ' ') ?? '', ...values].join(' ');
        }

        function tabButton(label: string): HTMLButtonElement | undefined {
            const host: HTMLElement = fixture.nativeElement;
            return Array.from(
                host.querySelectorAll<HTMLButtonElement>(
                    '.bindings-dialog__tab:not([hidden]) button, .bindings-dialog__tab:not([hidden]) .segmented__option'
                )
            ).find((candidate) => candidate.textContent?.trim() === label);
        }

        function clickInTab(label: string): void {
            const button = tabButton(label);
            if (!button) throw new Error(`No ${label} button in the open tab`);
            button.click();
            fixture.detectChanges();
        }

        function senderRows(): HTMLInputElement[] {
            const host: HTMLElement = fixture.nativeElement;
            return Array.from(
                host.querySelectorAll<HTMLInputElement>('.bindings-dialog__tab:not([hidden]) app-string-list input')
            );
        }

        function openBotApi(edited: ChatBinding): ChatBindingsDialogComponent {
            const component = open(edited);
            showTab('Bot API');
            return component;
        }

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

        it('warns while deliveries fail, with the last error', () => {
            openBotApi(
                binding({ delivery_failing_since: '2026-12-20T10:00:00+00:00', delivery_last_error: 'HTTP 500' })
            );
            expect(shownInTab()).toContain('HTTP 500');
        });

        it('is read-only without chats:update: no key buttons, nothing to edit', () => {
            permissions.can = (resource, action) => resource === ResourceCode.Chats && action !== ActionCode.Update;
            openBotApi(binding({ bot_api_enabled: true }));
            for (const label of ['Create bot key', 'Rotate bot key', 'Turn off bot API']) {
                expect(tabButton(label)).toBeUndefined();
            }
            expect(inputOf('delivery_url').disabled).toBe(true);
            for (const label of ['Any address', 'Only these addresses']) {
                expect(tabButton(label)?.disabled).toBe(true);
            }
            openBotApi(binding({}));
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
            "shows the server's refusal on %s under Allowed senders, on the Bot API tab, until the senders are edited",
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
    });
});
