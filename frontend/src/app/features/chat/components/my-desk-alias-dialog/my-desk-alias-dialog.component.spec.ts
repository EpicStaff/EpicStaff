import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Observable, of, Subject, throwError } from 'rxjs';

import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CHAT_BINDING_DEFAULTS, ChatBinding, ChatMyAliasResult } from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatMyAliasesStorageService } from '../../services/chat-my-aliases-storage.service';
import { MyDeskAliasDialogComponent } from './my-desk-alias-dialog.component';

const binding: ChatBinding = {
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Sales',
    bot_display_name: 'Ava',
    operator_display_name: 'Support',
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
};

// The dialog's buttons collapse their labels on overflow, which jsdom cannot measure.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const refusal = (status: number, error: unknown): Observable<never> =>
    throwError(() => new HttpErrorResponse({ status, error }));

describe('MyDeskAliasDialogComponent', () => {
    let fixture: ComponentFixture<MyDeskAliasDialogComponent>;
    const chatApi = { setMyAlias: vi.fn() };
    const dialogRef = createFakeDialogRef();

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const field = (): HTMLInputElement => host().querySelector('input')!;
    const error = (): HTMLElement | null => host().querySelector('.alias-dialog__error');
    const button = (label: string): HTMLButtonElement =>
        Array.from(host().querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => candidate.textContent?.trim() === label
        )!;

    /** Opens the dialog for the desk, with the user going by `alias` there now. */
    function open(alias: string | null = null): void {
        if (alias) {
            TestBed.inject(ChatMyAliasesStorageService).remember({ binding_id: 'b-1', alias, visible_name: alias });
        }
        fixture = TestBed.createComponent(MyDeskAliasDialogComponent);
        fixture.detectChanges();
    }

    function type(value: string): void {
        field().value = value;
        field().dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function save(): void {
        button('Save').click();
        fixture.detectChanges();
    }

    const result = (alias: string | null): ChatMyAliasResult => ({
        binding_id: 'b-1',
        alias,
        visible_name: alias ?? 'Support',
    });

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        TestBed.configureTestingModule({
            imports: [MyDeskAliasDialogComponent],
            providers: [
                { provide: ChatApiService, useValue: chatApi },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { binding } },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    // A decomposed accent (e + U+0301) is sent composed, as the service stores it; blank clears the name.
    it.each([
        { typed: `  Jose${String.fromCodePoint(0x301)} `, sent: 'José' },
        { typed: '   ', sent: null },
    ])('saves $typed as $sent, stores the answer and closes with it', ({ typed, sent }) => {
        open('Mike');
        chatApi.setMyAlias.mockReturnValueOnce(of(result(sent)));
        type(typed);
        save();

        expect(chatApi.setMyAlias).toHaveBeenCalledWith('b-1', sent);
        expect(TestBed.inject(ChatMyAliasesStorageService).aliasFor('b-1')).toBe(sent);
        expect(dialogRef.close).toHaveBeenCalledWith(result(sent));
    });

    it('closes without a request when the name did not change', () => {
        open('Mike');
        type(' Mike ');
        save();
        expect(chatApi.setMyAlias).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledWith();
    });

    it('sends one request while saving, however often Save or Enter is pressed', () => {
        open();
        chatApi.setMyAlias.mockReturnValueOnce(new Subject<ChatMyAliasResult>());
        type('Mike');
        const form = host().querySelector('form')!;
        form.dispatchEvent(new Event('submit'));
        fixture.detectChanges();
        host().querySelectorAll<HTMLButtonElement>('footer button')[1].click();
        form.dispatchEvent(new Event('submit'));
        expect(chatApi.setMyAlias).toHaveBeenCalledTimes(1);
    });

    it("refuses the desk's bot name, an invisible character or a name over 64 characters without sending or closing", () => {
        open();
        for (const value of [
            ' ava ',
            `Ava${String.fromCodePoint(0x200d)}`,
            `Mi${String.fromCodePoint(0x202e)}ke`,
            'a'.repeat(65),
        ]) {
            type(value);
            save();
            expect(error()).not.toBeNull();
        }
        expect(chatApi.setMyAlias).not.toHaveBeenCalled();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it.each([
        {
            case: 'a name taken on the desk',
            answer: refusal(409, {
                type: 'client_error',
                errors: [{ code: 'alias_taken', detail: 'taken', attr: null, context: null }],
            }),
        },
        {
            case: "the bot's name",
            answer: refusal(409, {
                type: 'client_error',
                errors: [{ code: 'alias_reserved', detail: 'reserved', attr: null, context: null }],
            }),
        },
        {
            case: 'a validation error',
            answer: refusal(400, {
                type: 'client_error',
                errors: [
                    {
                        code: 'validation_error',
                        detail: 'Value error, Must be plain text: U+2800 is not allowed.',
                        attr: 'alias',
                        context: null,
                    },
                ],
            }),
        },
        {
            case: 'any other failure',
            answer: refusal(404, {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'Gone.', attr: null, context: null }],
            }),
        },
    ])('keeps the dialog open with the typed name on $case', ({ answer }) => {
        open();
        chatApi.setMyAlias.mockReturnValueOnce(answer);
        type('Mike');
        save();

        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(error()).not.toBeNull();
        expect(field().value).toBe('Mike');
        expect(TestBed.inject(ChatMyAliasesStorageService).aliasFor('b-1')).toBeNull();
    });
});
