import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService, InputNumberComponent } from '@shared/components';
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
import { ChatContractFixComponent } from '../chat-contract-fix/chat-contract-fix.component';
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
    ...overrides,
});

// Each displayed name where the user can type it: the bot's on create and in the settings, the operator's in the settings.
const NAME_FIELDS_BY_MODE: [ChatBinding | null, 'bot_display_name' | 'operator_display_name'][] = [
    [null, 'bot_display_name'],
    [binding({}), 'bot_display_name'],
    [binding({}), 'operator_display_name'],
];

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
    };
    const permissions: { can: (resource: ResourceCode, action?: ActionCode) => boolean } = {
        can: (resource) => resource === ResourceCode.Chats,
    };

    const unknownFlow = () =>
        throwError(
            () =>
                new HttpErrorResponse({
                    status: 400,
                    error: { code: 'unknown_flow', message: 'The flow does not exist.' },
                })
        );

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

    /**
     * What is said about the field bound to `controlName`: the dialog's text its control points at with
     * aria-describedby. A help icon's tooltip describes the icon from outside the dialog, so it adds nothing.
     */
    function errorUnder(controlName: string): string {
        const host: HTMLElement = fixture.nativeElement;
        const described = Array.from(host.querySelectorAll(`[formControlName="${controlName}"] [aria-describedby]`));
        if (!described.length) throw new Error(`Nothing describes ${controlName}`);
        return described
            .flatMap((element) => (element.getAttribute('aria-describedby') ?? '').split(' '))
            .map((id) => host.querySelector(`[id="${id}"]`)?.textContent ?? '')
            .join(' ')
            .replace(/\s+/g, ' ')
            .trim();
    }

    function isMarkedInvalid(controlName: string): boolean {
        const host: HTMLElement = fixture.nativeElement;
        return host.querySelector(`[formControlName="${controlName}"] input[aria-invalid="true"]`) !== null;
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

    function clickSave(): void {
        const host: HTMLElement = fixture.nativeElement;
        const save = Array.from(host.querySelectorAll<HTMLButtonElement>('.bindings-dialog__actions button')).find(
            (button) => button.textContent?.trim() === 'Save'
        ) as HTMLButtonElement;
        save.click();
        fixture.detectChanges();
    }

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
                { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } },
                { provide: PermissionsService, useValue: permissions },
                { provide: DIALOG_DATA, useValue: dialogData },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('patches only the fields that changed', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ operator_display_name: 'Helpers' })));
        const component = open(binding({}));
        component.form.controls.operator_display_name.setValue('Helpers');
        component.submit();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { operator_display_name: 'Helpers' });
    });

    it('shows one row per saved origin and sends the rows as a list, trimmed and without the empty ones', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({})));
        const component = open(binding({ allowed_origins: ['https://a.example', 'https://b.example'] }));
        expect(originRows().map((row) => row.value)).toEqual(['https://a.example', 'https://b.example']);

        clickRemoveOrigin(0);
        clickAddOrigin();
        clickAddOrigin();
        typeOrigin(1, '  https://c.example ');
        component.submit();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', {
            allowed_origins: ['https://b.example', 'https://c.example'],
        });
    });

    it('shows one empty origin row for a desk without origins', () => {
        open(binding({ allowed_origins: [] }));
        expect(originRows().map((row) => row.value)).toEqual(['']);
    });

    it('sends no origins once the only row is removed', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({})));
        const component = open(binding({ allowed_origins: ['https://a.example'] }));
        clickRemoveOrigin(0);
        expect(originRows()).toEqual([]);
        component.submit();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { allowed_origins: [] });
    });

    it('leaves unchanged allowed origins out of the PATCH, however they are retyped', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
        const component = open(binding({ allowed_origins: ['https://a.example', 'https://b.example'] }));
        typeOrigin(0, ' https://a.example ');
        clickAddOrigin();
        typeNumber('max_turns', 100);
        component.submit();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { max_turns: 100 });
    });

    it('refuses an origin with a path on Save, saying why under it on the General tab', () => {
        const component = open(binding({ allowed_origins: ['https://a.example'] }));
        typeOrigin(0, 'https://a.example/chat');
        component.activeTab.set('limits');
        fixture.detectChanges();

        clickSave();

        expect(chatApi.updateBinding).not.toHaveBeenCalled();
        expect(component.activeTab()).toBe('general');
        expect(errorUnder('allowed_origins')).toBe('Use scheme and host only, e.g. https://www.example.com');
        expect(isMarkedInvalid('allowed_origins')).toBe(true);
    });

    it('saves other changes to a desk whose stored origin would fail the check', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
        open(binding({ allowed_origins: ['https://a.example/chat'] }));
        typeNumber('max_turns', 100);

        clickSave();

        expect(errorUnder('allowed_origins')).toBe('');
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { max_turns: 100 });
    });

    it('checks a stored origin once it is edited', () => {
        open(binding({ allowed_origins: ['https://a.example/chat'] }));
        typeOrigin(0, 'https://a.example/help');

        clickSave();

        expect(chatApi.updateBinding).not.toHaveBeenCalled();
        expect(errorUnder('allowed_origins')).toBe('Use scheme and host only, e.g. https://www.example.com');
    });

    it('takes an origin in upper case with a trailing slash, which the chat service normalizes', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({})));
        open(binding({ allowed_origins: [] }));
        typeOrigin(0, 'HTTPS://WWW.Example.COM/');

        clickSave();

        expect(errorUnder('allowed_origins')).toBe('');
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { allowed_origins: ['HTTPS://WWW.Example.COM/'] });
    });

    it('suggests a bot name in its empty field', () => {
        open(null);
        expect(inputOf('bot_display_name').placeholder).toBe('e.g. Bot');
    });

    it("sends the General fields edited in the settings, the bot name not following the desk's name", () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ name: 'Sales', graph_id: 6 })));
        const component = open(binding({ bot_display_name: 'Ava' }));
        component.form.controls.name.setValue('Sales');
        expect(component.form.controls.bot_display_name.value).toBe('Ava');
        component.form.controls.graph_id.setValue(6);
        component.form.controls.identity_mode.setValue('signed');
        component.submit();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', {
            name: 'Sales',
            graph_id: 6,
            identity_mode: 'signed',
        });
    });

    it('checks the stored flow again on opening the settings, showing the stored errors until it answers', () => {
        const check$ = new Subject<ChatContractCheck>();
        chatApi.checkContract.mockReturnValueOnce(check$);
        open(binding({ is_active: false, contract_errors: ['end node lacks reply'] }));
        expect(chatApi.checkContract).toHaveBeenCalledWith(5);
        expect(text('.bindings-dialog__contract-error')).toEqual(['end node lacks reply']);

        check$.next(contractCheck());
        fixture.detectChanges();
        expect(text('.bindings-dialog__contract-error')).toEqual([]);
    });

    it('checks the contract of a flow picked in the settings live', () => {
        const component = open(binding({}));
        chatApi.checkContract.mockReturnValueOnce(of(contractCheck(['start node lacks chat_history'])));
        component.form.controls.graph_id.setValue(6);
        fixture.detectChanges();
        expect(chatApi.checkContract).toHaveBeenLastCalledWith(6);
        expect(text('.bindings-dialog__contract-error')).toEqual(['start node lacks chat_history']);
    });

    it('checks the contract of a picked flow live and shows a missing flow as an error', () => {
        const component = open(null);
        fixture.detectChanges();
        chatApi.checkContract.mockReturnValueOnce(of(contractCheck(['end node lacks reply'])));
        component.form.controls.graph_id.setValue(5);
        fixture.detectChanges();
        expect(chatApi.checkContract).toHaveBeenCalledWith(5);
        expect(text('.bindings-dialog__contract-error')).toEqual(['end node lacks reply']);

        chatApi.checkContract.mockReturnValueOnce(unknownFlow());
        component.form.controls.graph_id.setValue(6);
        fixture.detectChanges();
        expect(text('.bindings-dialog__contract-error')).toEqual(['The flow does not exist.']);

        component.form.controls.graph_id.setValue(null);
        fixture.detectChanges();
        expect(text('.bindings-dialog__contract-error')).toEqual([]);
    });

    it('offers the fix for what the picked flow lacks, and checks the flow again once it is applied', () => {
        const component = open(null);
        const missing = { ...NOTHING_MISSING, start_variables: ['chat_history'] };
        chatApi.checkContract.mockReturnValueOnce(of(contractCheck(['start node lacks chat_history'], missing)));
        component.form.controls.graph_id.setValue(5);
        fixture.detectChanges();
        // Without the right to edit flows the panel only says what is missing and who can apply it.
        const [panel] = text('app-chat-contract-fix');
        expect(panel).toContain('Start node Domain variables: chat_history');
        expect(panel).toContain('Someone who can edit this flow must apply these changes.');

        fixture.debugElement.query(By.directive(ChatContractFixComponent)).triggerEventHandler('applied');
        fixture.detectChanges();

        expect(chatApi.checkContract).toHaveBeenLastCalledWith(5);
        expect(text('.bindings-dialog__contract-error')).toEqual([]);
        expect(text('app-chat-contract-fix')).toEqual([]);
    });

    it('keeps the errors and the fix together when checking the flow again fails', () => {
        const component = open(null);
        const missing = { ...NOTHING_MISSING, start_variables: ['chat_history'] };
        chatApi.checkContract.mockReturnValueOnce(of(contractCheck(['start node lacks chat_history'], missing)));
        component.form.controls.graph_id.setValue(5);
        fixture.detectChanges();

        chatApi.checkContract.mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 502 })));
        fixture.debugElement.query(By.directive(ChatContractFixComponent)).triggerEventHandler('applied');
        fixture.detectChanges();

        expect(text('.bindings-dialog__contract-error')).toEqual(['start node lacks chat_history']);
        expect(text('app-chat-contract-fix').length).toBe(1);
    });

    it('drops the fix of a flow as soon as another one is picked', () => {
        const component = open(null);
        const missing = { ...NOTHING_MISSING, end_outputs: ['reply'] };
        chatApi.checkContract.mockReturnValueOnce(of(contractCheck(['end node lacks reply'], missing)));
        component.form.controls.graph_id.setValue(5);
        fixture.detectChanges();
        expect(text('app-chat-contract-fix').length).toBe(1);

        chatApi.checkContract.mockReturnValueOnce(new Subject<ChatContractCheck>());
        component.form.controls.graph_id.setValue(6);
        fixture.detectChanges();

        expect(text('app-chat-contract-fix')).toEqual([]);
    });

    it('refuses a whitespace-only binding name and says so under Name, once', () => {
        const component = open(null);
        component.form.patchValue({ name: '   ', graph_id: 5 });
        clickSave();
        expect(chatApi.createBinding).not.toHaveBeenCalled();
        expect(errorUnder('name')).toBe('Value cannot be blank string.');
        expect(isMarkedInvalid('name')).toBe(true);
        expect(component.activeTab()).toBe('general');
    });

    it('says the flow is required under Flow when Save is pressed without one, and saves nothing', () => {
        const component = open(null);
        component.form.controls.name.setValue('Portal');
        fixture.detectChanges();
        expect(errorUnder('graph_id')).toBe('');

        clickSave();

        expect(chatApi.createBinding).not.toHaveBeenCalled();
        expect(errorUnder('graph_id')).toBe('This field is required.');
        expect(errorUnder('name')).toBe('');
        expect(component.activeTab()).toBe('general');
    });

    it('drops the check of a flow that was picked again before it answered', () => {
        const component = open(null);
        const slow$ = new Subject<ChatContractCheck>();
        chatApi.checkContract.mockReturnValueOnce(slow$).mockReturnValueOnce(of(contractCheck()));
        component.form.controls.graph_id.setValue(5);
        component.form.controls.graph_id.setValue(6);
        expect(slow$.observed).toBe(false);
        expect(component.contractErrors()).toEqual([]);
    });

    it('has no Active toggle and posts both display names, the bot one starting as "Bot", apart from the name', async () => {
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        const component = open(null);
        // The field's ngModel writes the input a microtask later.
        await fixture.whenStable();
        expect(text('app-toggle-switch')).not.toContain('Active');
        expect(component.form.contains('is_active')).toBe(false);
        expect(inputOf('bot_display_name').value).toBe('Bot');

        typeText('name', 'Portal');
        expect(inputOf('bot_display_name').value).toBe('Bot');
        component.form.controls.graph_id.setValue(5);
        component.submit();
        const body = chatApi.createBinding.mock.calls[0][0];
        expect(body).not.toHaveProperty('is_active');
        expect(body).toEqual(
            expect.objectContaining({ name: 'Portal', bot_display_name: 'Bot', operator_display_name: 'Support' })
        );
    });

    it('posts the bot name as typed on create', () => {
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        const component = open(null);
        typeText('bot_display_name', 'Ava');
        typeText('name', 'Portal');
        component.form.controls.graph_id.setValue(5);
        component.submit();
        expect(chatApi.createBinding.mock.calls[0][0]).toEqual(expect.objectContaining({ bot_display_name: 'Ava' }));
    });

    it('starts a new desk with one empty origin row and posts no origins when none is typed', () => {
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        const component = open(null);
        expect(originRows().map((row) => row.value)).toEqual(['']);

        typeText('name', 'Portal');
        component.form.controls.graph_id.setValue(5);
        component.submit();
        expect(chatApi.createBinding.mock.calls[0][0]).toEqual(expect.objectContaining({ allowed_origins: [] }));
    });

    it('requires both names within 64 characters: the bot name on create, the operator name in the settings', () => {
        for (const [edited, field] of NAME_FIELDS_BY_MODE) {
            const control = open(edited).form.controls[field];
            // As typing does.
            control.markAsDirty();
            control.setValue('');
            expect(control.valid).toBe(false);
            control.setValue('   ');
            expect(control.valid).toBe(false);
            // Blank to the service's strip too, which trim() would not strip.
            control.setValue(String.fromCodePoint(0x1c, 0x85));
            expect(control.valid).toBe(false);
            control.markAsTouched();
            fixture.detectChanges();
            expect(errorUnder(field)).toBe('This field is required.');
            control.setValue('x'.repeat(65));
            fixture.detectChanges();
            expect(errorUnder(field)).toBe('Use at most 64 characters.');
            control.setValue('x'.repeat(64));
            expect(control.valid).toBe(true);
            // Characters, not UTF-16 units.
            control.setValue(String.fromCodePoint(0x1f600).repeat(64));
            expect(control.valid).toBe(true);
        }
    });

    describe("the service's rules for the names visitors see", () => {
        const around = (codePoint: number): string => `Sup${String.fromCodePoint(codePoint)}port`;
        const reason = (codePoint: string): string =>
            `Remove the invisible or control character U+${codePoint}: visitors would not see it.`;

        it('refuses a typed name with a control, format or filler character, naming it, on either name field', () => {
            for (const [edited, field] of NAME_FIELDS_BY_MODE) {
                const component = open(edited);
                const control = component.form.controls[field];
                control.markAsDirty();
                control.markAsTouched();
                for (const [codePoint, name] of [
                    [0x202e, '202E'],
                    [0x200b, '200B'],
                    [0x3164, '3164'],
                    [0xfe00, 'FE00'],
                    [0xe0041, 'E0041'],
                ] as const) {
                    control.setValue(around(codePoint));
                    fixture.detectChanges();
                    expect(errorUnder(field)).toBe(reason(name));
                }
                component.submit();
            }
            expect(chatApi.createBinding).not.toHaveBeenCalled();
            expect(chatApi.updateBinding).not.toHaveBeenCalled();
        });

        it('keeps the joiner and variation selectors 15 and 16 that emoji need', () => {
            const component = open(null);
            const control = component.form.controls.bot_display_name;
            control.markAsDirty();
            control.setValue(`Ava ${String.fromCodePoint(0x1f469, 0x200d, 0x1f4bb, 0x2764, 0xfe0f, 0x2764, 0xfe0e)}`);
            expect(control.valid).toBe(true);
        });

        it('lets other edits through when names stored before the rules break them, until such a name is typed in', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({ max_turns: 100 })));
            const stored = around(0x200b);
            const component = open(binding({ bot_display_name: stored, operator_display_name: stored }));
            expect(component.form.controls.bot_display_name.valid).toBe(true);
            expect(component.form.controls.operator_display_name.valid).toBe(true);
            component.form.controls.max_turns.setValue(100);
            component.submit();
            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { max_turns: 100 });

            for (const field of ['bot_display_name', 'operator_display_name'] as const) {
                const control = component.form.controls[field];
                control.markAsDirty();
                control.setValue(`${stored}!`);
                expect(control.hasError('publicName')).toBe(true);
            }
        });

        it("checks a new desk's bot name from the start, before it is typed in", () => {
            const component = open(null);
            expect(component.form.controls.bot_display_name.valid).toBe(true);
            component.form.controls.bot_display_name.setValue(around(0x202e));
            expect(component.form.controls.bot_display_name.hasError('publicName')).toBe(true);
        });
    });

    it('warns when a save comes back paused on a failing contract', () => {
        chatApi.updateBinding.mockReturnValue(
            of(binding({ name: 'Sales', is_active: false, contract_errors: ['end node lacks reply'] }))
        );
        const component = open(binding({}));
        component.form.controls.name.setValue('Sales');
        component.submit();
        expect(TestBed.inject(ToastService).warning).toHaveBeenCalledWith(
            'Saved but paused: the flow does not meet the chat contract.'
        );
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalled();
    });

    it('shows the identity secret once after creating a signed binding', () => {
        const created: ChatBindingWithSecret = {
            ...binding({ id: 'b-2', identity_mode: 'signed' }),
            identity_secret: 'shh',
        };
        chatApi.createBinding.mockReturnValue(of(created));
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5, identity_mode: 'signed' });
        component.submit();
        fixture.detectChanges();
        expect(component.revealedSecret()).toBe('shh');
        expect(fixture.nativeElement.querySelector('app-copy-field')).not.toBeNull();
        expect(fixture.nativeElement.querySelector('form')).toBeNull();
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();

        (fixture.nativeElement.querySelector('.bindings-dialog__actions button') as HTMLButtonElement).click();
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalled();
    });

    it('closes with the binding it created, without the identity secret, and with nothing when nothing was saved', () => {
        const close = vi.mocked(TestBed.inject(DialogRef).close);
        const component = open(null);
        component.close();
        expect(close).toHaveBeenLastCalledWith(undefined);

        chatApi.createBinding.mockReturnValue(
            of({ ...binding({ id: 'b-2', identity_mode: 'signed' }), identity_secret: 'shh' })
        );
        component.form.patchValue({ name: 'Portal', graph_id: 5, identity_mode: 'signed' });
        component.submit();
        component.close();
        const result = close.mock.lastCall?.[0] as ChatBinding;
        expect(result.id).toBe('b-2');
        expect('identity_secret' in result).toBe(false);
    });

    it('closes with the created binding at once when no secret is issued', () => {
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-3' }), identity_secret: null }));
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5 });
        component.submit();
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(expect.objectContaining({ id: 'b-3' }));
    });

    it('prefills the budgets on create from the server defaults and posts them', () => {
        chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
        const component = open(null);
        expect(component.form.controls.token_budget_per_conversation.value).toBe(50_000);
        expect(component.form.controls.daily_token_budget.value).toBe(1_000_000);
        component.form.patchValue({ name: 'Portal', graph_id: 5 });
        component.submit();
        expect(chatApi.createBinding).toHaveBeenCalledWith(
            expect.objectContaining({
                name: 'Portal',
                token_budget_per_conversation: 50_000,
                daily_token_budget: 1_000_000,
            })
        );
    });

    it('requires both budgets on create', () => {
        const component = open(null);
        component.form.patchValue({ name: 'Portal', graph_id: 5, daily_token_budget: null });
        expect(component.form.controls.daily_token_budget.hasError('required')).toBe(true);
        expect(component.form.valid).toBe(false);
        component.submit();
        // Creating shows General alone: the missing default is said above the form.
        expect(component.activeTab()).toBe('general');
        expect(component.errorMessage()).toBe(
            "Couldn't fill in this desk's default settings. Close the dialog and try again."
        );
    });

    it('creates on General alone, without tabs; the settings open on General, the first of four tabs', () => {
        const host = (): HTMLElement => fixture.nativeElement;
        const visibleTabs = () =>
            Array.from(host().querySelectorAll<HTMLElement>('.bindings-dialog__tab')).map((tab) => !tab.hidden);
        open(null);
        expect(host().querySelector('app-tab-button')).toBeNull();
        expect(visibleTabs()).toEqual([true, false, false, false]);

        open(binding({}));
        expect(text('app-tab-button')).toEqual(['General', 'Limits', 'Handoff', 'Inactivity']);
        expect(visibleTabs()).toEqual([true, false, false, false]);
        (host().querySelectorAll('app-tab-button button')[2] as HTMLButtonElement).click();
        fixture.detectChanges();
        expect(visibleTabs()).toEqual([false, false, true, false]);
    });

    it('opens the first settings tab with an invalid field on Save, General included', () => {
        const component = open(binding({}));
        component.activeTab.set('handoff');
        component.form.controls.daily_token_budget.setValue(null);
        fixture.detectChanges();
        // Save stays clickable so it can lead the user to the field.
        const save = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                '.bindings-dialog__actions button'
            )
        ).find((button) => button.textContent?.trim() === 'Save') as HTMLButtonElement;
        expect(save.disabled).toBe(false);
        save.click();
        fixture.detectChanges();
        expect(chatApi.updateBinding).not.toHaveBeenCalled();
        expect(component.activeTab()).toBe('limits');

        component.form.controls.name.setValue('   ');
        save.click();
        fixture.detectChanges();
        expect(chatApi.updateBinding).not.toHaveBeenCalled();
        expect(component.activeTab()).toBe('general');
    });

    describe('style and inactivity rules', () => {
        const radios = (): HTMLInputElement[] =>
            Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLInputElement>('input[type="radio"]')
            );
        const inputNumber = (label: string) =>
            fixture.debugElement
                .queryAll(By.css('app-input-number'))
                .map((element) => element.componentInstance as InputNumberComponent)
                .find((input) => input.label() === label);
        const showInactivity = (component: ChatBindingsDialogComponent): void => {
            component.activeTab.set('inactivity');
            fixture.detectChanges();
        };

        it('asks for the style on create as two native radios in a group, Support preselected, and sends it', () => {
            chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
            const component = open(null);
            fixture.detectChanges();
            const fieldset = (fixture.nativeElement as HTMLElement).querySelector('fieldset.bindings-dialog__style')!;
            expect(fieldset.querySelector('legend')?.textContent?.trim()).toBe('Style');
            const textOf = (id: string | null): string | undefined =>
                id ? document.getElementById(id)?.textContent?.trim() : undefined;
            // Named by the title alone, described by the line: the line is read once.
            expect(radios().map((radio) => [textOf(radio.getAttribute('aria-labelledby')), radio.checked])).toEqual([
                ['Support', true],
                ['Ongoing', false],
            ]);
            expect(textOf(radios()[1].getAttribute('aria-describedby'))).toContain('never closes by itself');
            // One group: the same name in the same form, so the browser gives it one Tab stop and the arrow keys
            // (which jsdom does not move between radios, so they are not pressed here).
            expect(radios().map((radio) => radio.name)).toEqual(['style', 'style']);
            expect(radios()[0].form).not.toBeNull();
            expect(radios()[1].form).toBe(radios()[0].form);

            component.form.patchValue({ name: 'Portal', graph_id: 5 });
            component.submit();
            expect(chatApi.createBinding).toHaveBeenCalledWith(expect.objectContaining({ style: 'support' }));

            radios()[1].click();
            fixture.detectChanges();
            expect(component.form.controls.style.value).toBe('ongoing');
        });

        it("fills the rules on create from the server's defaults, typed in minutes and hours, and posts them in seconds", () => {
            chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
            const component = open(null);
            const controls = component.form.controls;
            expect(controls.response_time_minutes.value).toBe(10);
            expect(controls.on_response_timeout.value).toBe('handback');
            expect(controls.handback_message.value).toBe('Nobody could answer in time. The bot is back.');
            expect(controls.close_after_hours.value).toBe(24);

            component.form.patchValue({ name: 'Portal', graph_id: 5 });
            component.submit();
            expect(chatApi.createBinding).toHaveBeenCalledWith(
                expect.objectContaining({
                    response_time_seconds: 600,
                    on_response_timeout: 'handback',
                    handback_message: 'Nobody could answer in time. The bot is back.',
                    close_after_seconds: 86_400,
                })
            );
            const body = chatApi.createBinding.mock.calls[0][0];
            expect(body).not.toHaveProperty('response_time_minutes');
            expect(body).not.toHaveProperty('close_after_hours');
        });

        it('names the default and the cap of each duration in its tooltip and caps its input', () => {
            open(null);
            showInactivity(fixture.componentInstance);
            const responseTime = inputNumber('Response time (minutes)')!;
            expect(responseTime.max()).toBe(1440);
            expect(responseTime.tooltipText()).toContain('Default 10, at most 1,440 on this deployment.');
            const closeAfter = inputNumber('Close after (hours)')!;
            expect(closeAfter.max()).toBe(720);
            expect(closeAfter.tooltipText()).toContain('Default 24, at most 720 on this deployment.');
        });

        it('keeps untouched durations out of the PATCH, even a stored one that is no whole number of minutes', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({ name: 'Sales' })));
            const component = open(binding({ response_time_seconds: 90, close_after_seconds: 5400 }));
            expect(component.form.controls.response_time_minutes.value).toBe(2);
            expect(component.form.controls.close_after_hours.value).toBe(2);
            component.form.controls.name.setValue('Sales');
            component.submit();
            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { name: 'Sales' });
        });

        it('sends a typed duration in seconds, and a changed action and notice', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({})));
            const component = open(binding({}));
            const controls = component.form.controls;
            controls.response_time_minutes.markAsDirty();
            controls.response_time_minutes.setValue(5);
            controls.close_after_hours.markAsDirty();
            controls.close_after_hours.setValue(48);
            controls.on_response_timeout.setValue('overdue');
            controls.handback_message.setValue('');
            component.submit();
            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', {
                response_time_seconds: 300,
                close_after_seconds: 172_800,
                on_response_timeout: 'overdue',
                handback_message: '',
            });
        });

        it('shows the hand-back notice only for hand back', () => {
            const component = open(binding({}));
            showInactivity(component);
            const notice = (): Element | undefined =>
                Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('app-textarea')).find((element) =>
                    element.textContent?.includes('Hand-back notice')
                );
            expect(notice()).toBeDefined();

            component.form.controls.on_response_timeout.setValue('overdue');
            fixture.detectChanges();
            expect(notice()).toBeUndefined();
        });

        it('shows close after as Never on Ongoing, out of the checks and the PATCH, and back on Support', () => {
            chatApi.updateBinding.mockReturnValue(of(binding({ style: 'ongoing' })));
            const component = open(binding({}));
            showInactivity(component);
            component.form.controls.style.setValue('ongoing');
            fixture.detectChanges();

            const never = inputNumber('Close after (hours)')!;
            expect(never.placeholder()).toBe('Never');
            expect(never.isDisabled()).toBe(true);
            expect(never.value()).toBeNull();
            expect(component.form.controls.close_after_hours.disabled).toBe(true);

            component.submit();
            expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { style: 'ongoing' });

            component.form.controls.style.setValue('support');
            fixture.detectChanges();
            expect(component.form.controls.close_after_hours.enabled).toBe(true);
            expect(inputNumber('Close after (hours)')!.value()).toBe(24);
        });

        it('opens an Ongoing desk with close after as Never', () => {
            const component = open(binding({ style: 'ongoing', on_response_timeout: 'wait' }));
            expect(component.form.controls.close_after_hours.disabled).toBe(true);
            expect(component.isOngoing()).toBe(true);
        });

        it('warns that an Ongoing desk with Keep waiting can leave a visitor waiting for ever', () => {
            const component = open(binding({}));
            showInactivity(component);
            // The Inactivity tab's hints only: the Limits tab has its own, about the budgets.
            const hint = (): string => {
                const host: HTMLElement = fixture.nativeElement;
                const inactivityTab = host
                    .querySelector('[formControlName="on_response_timeout"]')
                    ?.closest('.bindings-dialog__tab');
                return Array.from(inactivityTab?.querySelectorAll('app-hint-message') ?? [])
                    .map((element) => element.textContent?.replace(/\s+/g, ' ').trim() ?? '')
                    .join(' ');
            };
            component.form.controls.on_response_timeout.setValue('wait');
            fixture.detectChanges();
            expect(hint()).toBe('');

            component.form.controls.style.setValue('ongoing');
            fixture.detectChanges();
            expect(hint()).toContain('they can wait for a person for ever');

            component.form.controls.on_response_timeout.setValue('handback');
            fixture.detectChanges();
            expect(hint()).toBe('');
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
            component.submit();
            const body = chatApi.createBinding.mock.calls[0][0];
            expect(body).not.toHaveProperty('handback_message');
            expect(body).toEqual(expect.objectContaining({ response_time_seconds: 600, close_after_seconds: 86_400 }));

            // Typed empty, it is sent empty: post nothing.
            component.form.controls.handback_message.setValue('');
            component.submit();
            expect(chatApi.createBinding.mock.calls[1][0]).toEqual(expect.objectContaining({ handback_message: '' }));
        });

        it("preselects the server's default style on a new desk, and the client's only when the limits failed", () => {
            chatApi.getBindingLimits.mockReturnValue(
                of({ ...LIMITS, defaults: { ...LIMITS.defaults, style: 'ongoing' } })
            );
            chatApi.createBinding.mockReturnValue(of({ ...binding({ id: 'b-2' }), identity_secret: null }));
            const component = open(null);
            expect(component.form.controls.style.value).toBe('ongoing');
            expect(component.form.controls.close_after_hours.disabled).toBe(true);
            component.form.patchValue({ name: 'Portal', graph_id: 5 });
            component.submit();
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

        describe('the warning about existing conversations', () => {
            /** The effects listed on the tab shown. */
            const shownEffects = (): string[] =>
                text('.bindings-dialog__tab:not([hidden]) .bindings-dialog__backlog li');

            /** Edits as the user would, then renders. */
            function edit(change: () => void): void {
                change();
                fixture.detectChanges();
            }

            /** As typing does: a duration control counts once dirty. */
            function type(control: FormControl<number | null>, units: number): void {
                control.markAsDirty();
                control.setValue(units);
            }

            it('says nothing on create, whatever the rules', () => {
                const component = open(null);
                edit(() => {
                    component.form.controls.style.setValue('ongoing');
                    component.form.controls.style.setValue('support');
                    type(component.form.controls.response_time_minutes, 1);
                    type(component.form.controls.close_after_hours, 1);
                });
                showInactivity(component);
                expect(component.backlogEffects()).toEqual([]);
                expect((fixture.nativeElement as HTMLElement).querySelector('.bindings-dialog__backlog')).toBeNull();
            });

            it('says nothing when no change acts on existing conversations', () => {
                const component = open(binding({}));
                const controls = component.form.controls;
                showInactivity(component);
                edit(() => {
                    controls.name.setValue('Sales');
                    type(controls.response_time_minutes, 20);
                    type(controls.close_after_hours, 48);
                    controls.handback_message.setValue('Back to the bot, sorry.');
                });
                expect(shownEffects()).toEqual([]);

                // A shorter response time that only marks overdue, or keeps waiting, reaches no visitor.
                edit(() => {
                    type(controls.response_time_minutes, 1);
                    controls.on_response_timeout.setValue('overdue');
                });
                expect(shownEffects()).toEqual([]);
                edit(() => controls.on_response_timeout.setValue('wait'));
                expect(shownEffects()).toEqual([]);
            });

            it('warns that switching to Support closes the conversations silent for longer, on General too', () => {
                const component = open(binding({ style: 'ongoing', on_response_timeout: 'wait' }));
                edit(() => radios()[0].click());
                expect(component.activeTab()).toBe('general');
                expect(shownEffects()).toEqual(['Conversations with no message for more than 24 hours close.']);
                expect(
                    (fixture.nativeElement as HTMLElement)
                        .querySelector('.bindings-dialog__tab:not([hidden]) .bindings-dialog__backlog .hint-message')
                        ?.classList.contains('hint-message--warning')
                ).toBe(true);

                showInactivity(component);
                expect(shownEffects()).toEqual(['Conversations with no message for more than 24 hours close.']);

                // Back to Ongoing before saving: nothing to warn about.
                component.activeTab.set('general');
                edit(() => radios()[1].click());
                expect(shownEffects()).toEqual([]);
            });

            it('describes Save by the warning while it applies, so it is read before saving from any tab', () => {
                const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
                const saveButton = (): HTMLButtonElement =>
                    Array.from(host().querySelectorAll<HTMLButtonElement>('.bindings-dialog__actions button')).find(
                        (button) => button.textContent?.trim() === 'Save'
                    )!;
                const component = open(binding({ style: 'ongoing', on_response_timeout: 'wait' }));
                expect(saveButton().hasAttribute('aria-describedby')).toBe(false);

                edit(() => component.form.controls.style.setValue('support'));
                // On General, where the switch was made; the copy it points at is the Inactivity tab's, hidden here.
                expect(component.activeTab()).toBe('general');
                const description = document.getElementById(saveButton().getAttribute('aria-describedby')!);
                expect(description?.textContent).toContain('Applies to this desk');
                expect(description?.textContent).toContain(
                    'Conversations with no message for more than 24 hours close.'
                );
                // One id only, though the warning shows on both tabs.
                expect(host().querySelectorAll(`[id="${description?.id}"]`)).toHaveLength(1);

                edit(() => component.form.controls.style.setValue('ongoing'));
                expect(saveButton().hasAttribute('aria-describedby')).toBe(false);
            });

            it('warns that a shorter close after closes the conversations silent for longer, on Inactivity only', () => {
                const component = open(binding({}));
                edit(() => type(component.form.controls.close_after_hours, 1));
                expect(shownEffects()).toEqual([]);
                showInactivity(component);
                expect(shownEffects()).toEqual(['Conversations with no message for more than 1 hour close.']);
            });

            it('warns that switching to hand back hands back the visitors who waited longer, with the notice if any', () => {
                const component = open(binding({ on_response_timeout: 'wait' }));
                showInactivity(component);
                edit(() => component.form.controls.on_response_timeout.setValue('handback'));
                expect(shownEffects()).toEqual([
                    'Visitors who have waited for a person for more than 10 minutes go back to the bot, including ' +
                        'ones an operator has taken over, with the hand-back notice.',
                ]);

                edit(() => component.form.controls.handback_message.setValue('  '));
                expect(shownEffects()).toEqual([
                    'Visitors who have waited for a person for more than 10 minutes go back to the bot, including ' +
                        'ones an operator has taken over.',
                ]);
            });

            it('warns that a shorter response time with hand back hands back more visitors, both effects listed', () => {
                const component = open(binding({}));
                showInactivity(component);
                edit(() => {
                    type(component.form.controls.response_time_minutes, 1);
                    type(component.form.controls.close_after_hours, 1);
                });
                expect(shownEffects()).toEqual([
                    'Conversations with no message for more than 1 hour close.',
                    'Visitors who have waited for a person for more than 1 minute go back to the bot, including ' +
                        'ones an operator has taken over, with the hand-back notice.',
                ]);
            });
        });

        it('opens the Inactivity tab on Save when a rule is invalid there', () => {
            const component = open(binding({}));
            component.form.controls.response_time_minutes.setValue(null);
            component.submit();
            expect(chatApi.updateBinding).not.toHaveBeenCalled();
            expect(component.activeTab()).toBe('inactivity');
        });

        it('blocks a typed duration above the deployment cap locally, in its unit', () => {
            const component = open(binding({}));
            showInactivity(component);
            typeNumber('response_time_minutes', 1441);
            // Said while typing, as the field turns red, not only once it is left.
            expect(errorUnder('response_time_minutes')).toBe('At most 1,440 minutes on this deployment.');
            expect(isMarkedInvalid('response_time_minutes')).toBe(true);
            clickSave();
            expect(chatApi.updateBinding).not.toHaveBeenCalled();
        });

        it('shows duration_above_cap on the refused duration, in its unit, on its tab', () => {
            chatApi.updateBinding.mockReturnValue(
                throwError(
                    () =>
                        new HttpErrorResponse({
                            status: 400,
                            error: {
                                code: 'duration_above_cap',
                                message: 'Above the cap.',
                                field: 'close_after_seconds',
                                max: 172_800,
                            },
                        })
                )
            );
            const component = open(binding({}));
            fixture.detectChanges();
            component.form.controls.close_after_hours.markAsDirty();
            component.form.controls.close_after_hours.setValue(72);
            component.submit();
            fixture.detectChanges();
            expect(errorUnder('close_after_hours')).toBe('At most 48 hours on this deployment.');
            expect(component.errorMessage()).toBeNull();
            expect(component.activeTab()).toBe('inactivity');
        });
    });

    it('caps each budget input at the deployment cap and names the default and cap in its tooltip', () => {
        open(null);
        fixture.detectChanges();
        const input = (field: string) =>
            fixture.debugElement.query(By.css(`app-input-number[formControlName="${field}"]`)).componentInstance as {
                max: () => number | null;
                tooltipText: () => string;
            };
        expect(input('token_budget_per_conversation').max()).toBe(200_000);
        expect(input('daily_token_budget').max()).toBe(5_000_000);
        expect(input('daily_token_budget').tooltipText()).toContain('Default 1,000,000, at most 5,000,000');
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

    it('blocks a budget above the deployment cap locally with the cap message', () => {
        const component = open(binding({}));
        fixture.detectChanges();
        typeNumber('daily_token_budget', 5_000_001);
        expect(errorUnder('daily_token_budget')).toBe('At most 5,000,000 on this deployment.');
        clickSave();
        expect(chatApi.updateBinding).not.toHaveBeenCalled();

        typeNumber('daily_token_budget', 5_000_000);
        expect(errorUnder('daily_token_budget')).toBe('');
        expect(isMarkedInvalid('daily_token_budget')).toBe(false);
        expect(component.form.valid).toBe(true);
    });

    it('does not block other edits on a stored budget above a lowered cap, only a typed one', () => {
        chatApi.updateBinding.mockReturnValue(of(binding({ name: 'Sales' })));
        const component = open(binding({ daily_token_budget: 9_000_000 }));
        fixture.detectChanges();
        component.form.controls.name.setValue('Sales');
        expect(component.form.controls.daily_token_budget.errors).toBeNull();
        component.submit();
        expect(chatApi.updateBinding).toHaveBeenCalledWith('b-1', { name: 'Sales' });

        chatApi.updateBinding.mockClear();
        const again = open(binding({ daily_token_budget: 9_000_000 }));
        again.form.controls.daily_token_budget.markAsDirty();
        again.form.controls.daily_token_budget.setValue(8_000_000);
        clickSave();
        expect(errorUnder('daily_token_budget')).toBe('At most 5,000,000 on this deployment.');
        expect(chatApi.updateBinding).not.toHaveBeenCalled();
    });

    it('leaves the budgets empty and required when the limits failed to load', () => {
        chatApi.getBindingLimits.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
        const component = open(null);
        expect(TestBed.inject(ToastService).error).toHaveBeenCalled();
        component.form.patchValue({ name: 'Portal', graph_id: 5 });
        expect(component.form.controls.token_budget_per_conversation.value).toBeNull();

        clickSave();

        expect(chatApi.createBinding).not.toHaveBeenCalled();
        // Not on the General a new desk shows: said above the form, and marked on the hidden fields.
        expect(component.activeTab()).toBe('general');
        expect(component.errorMessage()).toBe(
            "Couldn't fill in this desk's default settings. Close the dialog and try again."
        );
        for (const field of [
            'token_budget_per_conversation',
            'daily_token_budget',
            'response_time_minutes',
            'close_after_hours',
        ]) {
            expect(errorUnder(field)).toBe('This field is required.');
            expect(isMarkedInvalid(field)).toBe(true);
        }
        expect(errorUnder('on_response_timeout')).toBe('This field is required.');
    });

    it.each([
        { field: 'daily_token_budget' },
        { field: 'unknown_field', max: 50_000_000 },
        { max: 50_000_000 },
        { field: 'daily_token_budget', max: null },
    ])('falls back to the error banner for a malformed budget_above_cap body %o', (extra) => {
        chatApi.updateBinding.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 400,
                        error: { code: 'budget_above_cap', message: 'Above the cap.', ...extra },
                    })
            )
        );
        const component = open(binding({}));
        // Under the cap the dialog knows, so only the server can refuse it.
        component.form.controls.daily_token_budget.setValue(4_000_000);
        component.submit();
        expect(component.errorMessage()).not.toBeNull();
        expect(component.form.controls.daily_token_budget.valid).toBe(true);
        expect(component.form.controls.token_budget_per_conversation.valid).toBe(true);
    });

    it('shows budget_above_cap on the refused budget input with the deployment max', () => {
        chatApi.updateBinding.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 400,
                        error: {
                            code: 'budget_above_cap',
                            message: 'Above the cap.',
                            field: 'daily_token_budget',
                            max: 3_000_000,
                        },
                    })
            )
        );
        const component = open(binding({}));
        // Render the form first, as the user sees it: binding formControlName re-validates and would clear the error.
        fixture.detectChanges();
        // Under the cap the dialog knows, so only the server can refuse it.
        component.form.controls.daily_token_budget.setValue(4_000_000);
        component.submit();
        fixture.detectChanges();
        expect(errorUnder('daily_token_budget')).toBe('At most 3,000,000 on this deployment.');
        expect(errorUnder('token_budget_per_conversation')).toBe('');
        expect(component.errorMessage()).toBeNull();
        expect(component.activeTab()).toBe('limits');

        component.form.controls.daily_token_budget.setValue(2_000_000);
        fixture.detectChanges();
        expect(errorUnder('daily_token_budget')).toBe('');
    });
    describe("the server's refusals of a name field", () => {
        const refused = (error: unknown) =>
            throwError(() => new HttpErrorResponse({ status: (error as { status: number }).status, error }));

        const announcement = (): string | undefined =>
            text('.bindings-dialog__form > [role="alert"]').find((message) => message !== '');

        /** Creates a desk with both names, which the server refuses with `body`. */
        function saveRefused(body: unknown): ChatBindingsDialogComponent {
            chatApi.createBinding.mockReturnValue(refused(body));
            const component = open(null);
            component.form.patchValue({ name: 'Portal', graph_id: 5 });
            component.form.controls.bot_display_name.setValue('Mike');
            component.form.controls.operator_display_name.setValue('Helpers');
            component.submit();
            fixture.detectChanges();
            return component;
        }

        it('shows bot_name_taken under the bot name, says it, and stays open without a toast', () => {
            const message =
                'An operator on this desk already uses this name; visitors could not tell the bot from them. Choose another bot name.';
            const component = saveRefused({ status: 409, code: 'bot_name_taken', message, field: 'bot_display_name' });

            expect(errorUnder('bot_display_name')).toBe(message);
            expect(announcement()).toBe(`Displayed bot name: ${message}`);
            expect(component.errorMessage()).toBeNull();
            expect(component.activeTab()).toBe('general');
            expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();
            expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();

            // Gone with the next edit of the field, and the save goes out again.
            component.form.controls.bot_display_name.setValue('Ava');
            fixture.detectChanges();
            expect(errorUnder('bot_display_name')).toBe('');
            expect(component.form.valid).toBe(true);
        });

        it('shows refused characters and lengths on the fields the validation errors name, without the validator prefix', () => {
            const component = saveRefused({
                status: 400,
                code: 'validation_error',
                message: 'Validation failed for PATCH /chat/operator/v1/bindings/b-1',
                errors: [
                    {
                        message: 'Value error, Must be plain text: U+202E is not allowed.',
                        key: 'bot_display_name',
                        source: 'body',
                    },
                    { message: 'Value error, Must be at most 64 characters.', key: 'data.operator_display_name' },
                ],
            });

            expect(errorUnder('bot_display_name')).toBe('Must be plain text: U+202E is not allowed.');
            expect(announcement()).toBe(
                'Displayed bot name: Must be plain text: U+202E is not allowed. ' +
                    'Displayed operator name: Must be at most 64 characters.'
            );
            // General, the one a new desk shows; the other refusal waits on its own (hidden) tab.
            expect(component.activeTab()).toBe('general');
            component.activeTab.set('handoff');
            fixture.detectChanges();
            expect(errorUnder('operator_display_name')).toBe('Must be at most 64 characters.');
            expect(component.errorMessage()).toBeNull();
            expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
        });

        it('says validation errors that name no field of the dialog in the banner, beside the placed ones', () => {
            const component = saveRefused({
                status: 400,
                code: 'validation_error',
                message: 'Validation failed',
                errors: [
                    { message: 'Value error, Must be plain text: U+0007 is not allowed.', key: 'bot_display_name' },
                    { message: 'Input should be a valid list', key: 'allowed_origins' },
                ],
            });
            expect(errorUnder('bot_display_name')).toBe('Must be plain text: U+0007 is not allowed.');
            expect(component.errorMessage()).toBe('Input should be a valid list');
        });

        it('keeps the banner for a validation error that names no field', () => {
            const component = saveRefused({
                status: 400,
                code: 'validation_error',
                message: 'The body is nested too deeply.',
            });
            expect(component.errorMessage()).toBe('The body is nested too deeply.');
            expect(errorUnder('bot_display_name')).toBe('');
            expect(announcement()).toBeUndefined();
        });
    });

    it('fills the budgets with the server defaults when the limits arrive after a create dialog opened', () => {
        const limits$ = new Subject<ChatBindingLimits>();
        chatApi.getBindingLimits.mockReturnValue(limits$);
        const component = open(null);
        expect(component.form.controls.daily_token_budget.value).toBeNull();
        limits$.next(LIMITS);
        fixture.detectChanges();
        expect(component.form.controls.token_budget_per_conversation.value).toBe(50_000);
        expect(component.form.controls.daily_token_budget.value).toBe(1_000_000);
    });

    it('titles the dialog by mode and offers Rotate key only for an existing binding', () => {
        open(null);
        expect(text('.bindings-dialog__title')).toEqual(['Create desk']);
        expect(text('.bindings-dialog__actions app-button')).not.toContain('Rotate key');

        open(binding({}));
        expect(text('.bindings-dialog__title')).toEqual(['Desk settings']);
        expect(text('.bindings-dialog__actions app-button')).toContain('Rotate key');
    });

    it('offers no Delete desk: the desk toolbar deletes a desk', () => {
        open(binding({}));
        expect(text('.bindings-dialog__actions app-button')).toEqual(['Rotate key', 'Cancel', 'Save']);
    });

    it('rotates the key after a danger confirm and diffs later saves against the rotated binding', () => {
        const confirmation = TestBed.inject(ConfirmationDialogService);
        vi.mocked(confirmation.confirm).mockReturnValue(of(true));
        chatApi.rotateKey.mockReturnValue(of(binding({ public_key: 'pk-2' })));
        const component = open(binding({}));
        component.rotateKey();
        expect(vi.mocked(confirmation.confirm).mock.calls[0][0]).toEqual(
            expect.objectContaining({ title: 'Rotate public key', type: 'danger' })
        );
        expect(chatApi.rotateKey).toHaveBeenCalledWith('b-1');
        expect(component.binding()?.public_key).toBe('pk-2');
        expect(TestBed.inject(ToastService).success).toHaveBeenCalledWith('Public key rotated');

        component.close();
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(expect.objectContaining({ public_key: 'pk-2' }));
    });
});
