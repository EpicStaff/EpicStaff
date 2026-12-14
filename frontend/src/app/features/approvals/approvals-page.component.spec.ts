import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ConfigService } from '../../services/config';
import { ToastService } from '../../services/notifications';
import { ApprovalsPageComponent } from './approvals-page.component';

const OPEN_ROW = {
    id: 31,
    status: 'pending',
    message: 'Approve the refund of 40 EUR?',
    flow: { id: 4, name: 'Refunds' },
    session_id: 12,
    created_at: '2026-12-10T09:00:00Z',
    expires_at: null,
    decided_at: null,
    decided_by_display: null,
    decision_comment: null,
    can_open_session: true,
    response_type: 'boolean',
    choices: [],
    allow_multiple_choices: false,
    answer: null,
};
const OPTIONS = ['Refund in full', 'Partial refund', 'Store credit'];
const ONE_ANSWER_ROW = { ...OPEN_ROW, response_type: 'choices', choices: OPTIONS };
const SEVERAL_ANSWERS_ROW = { ...ONE_ANSWER_ROW, allow_multiple_choices: true };
const TEXT_ROW = { ...OPEN_ROW, response_type: 'text' };
const DECIDED_BY_ANOTHER = {
    ...OPEN_ROW,
    status: 'approved',
    decided_at: '2026-12-10T09:05:00Z',
    decided_by_display: 'Zoe Admin',
};

function page<T>(results: T[]) {
    return { count: results.length, next: null, previous: null, results };
}

const isListRead = (request: HttpRequest<unknown>) =>
    request.method === 'GET' && request.urlWithParams.includes('/api/approval-requests/');
const isDecide = (request: HttpRequest<unknown>) =>
    request.method === 'POST' && request.url === `/api/approval-requests/${OPEN_ROW.id}/decide/`;

describe('ApprovalsPageComponent', () => {
    let httpMock: HttpTestingController;
    let toast: Record<'success' | 'error' | 'warning' | 'info' | 'show', ReturnType<typeof vi.fn>>;
    let fixture: ComponentFixture<ApprovalsPageComponent>;

    /** Answers every pending list read: the Open tab gets `open`, the Decided tab `decided`. */
    function serveLists(open: object[], decided: object[]): void {
        for (const read of httpMock.match(isListRead)) {
            read.flush(page(read.request.urlWithParams.includes('decided') ? decided : open));
        }
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function button(label: string): HTMLElement | undefined {
        return Array.from(element().querySelectorAll<HTMLElement>('button, [role="tab"]')).find(
            (candidate) => candidate.textContent?.trim() === label
        );
    }

    function writeComment(text: string): void {
        const field = element().querySelector<HTMLInputElement | HTMLTextAreaElement>(
            'textarea, input[type="text"], input:not([type])'
        )!;
        field.value = text;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** Reloads the Open tab so it shows only `row`. */
    function showOpen(row: object): void {
        button('Decided')!.click();
        fixture.detectChanges();
        serveLists([], []);
        button('Open')!.click();
        fixture.detectChanges();
        serveLists([row], []);
    }

    /** Clicks the option shown as `option`, through its label when it has one. */
    function choose(option: string): void {
        const shown = Array.from(element().querySelectorAll<HTMLElement>('*')).find(
            (candidate) =>
                candidate.textContent?.trim() === option &&
                !Array.from(candidate.children).some((child) => child.textContent?.trim() === option)
        );
        expect(shown, `option ${option}`).toBeDefined();
        (shown!.closest('label') ?? shown!).click();
        fixture.detectChanges();
    }

    function typeAnswer(text: string): void {
        const field = element().querySelector<HTMLTextAreaElement>('textarea')!;
        field.value = text;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function submit(): void {
        const shown = button('Submit');
        expect(shown, 'Submit button').toBeDefined();
        shown!.click();
        fixture.detectChanges();
    }

    function toastTexts(): string {
        return JSON.stringify(Object.values(toast).flatMap((method) => method.mock.calls));
    }

    afterEach(() => vi.unstubAllGlobals());

    beforeEach(() => {
        // jsdom has no ResizeObserver; the shared button's collapse-on-overflow needs one.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn(), show: vi.fn() };
        TestBed.configureTestingModule({
            imports: [ApprovalsPageComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: ToastService, useValue: toast },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(ApprovalsPageComponent);
        fixture.detectChanges();
        serveLists([OPEN_ROW], []);
    });

    it('sends the decision with the comment written on the row', () => {
        writeComment('Looks fine');

        button('Approve')!.click();
        fixture.detectChanges();

        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual({ decision: 'approved', comment: 'Looks fine' });
    });

    it.each([
        {
            form: 'Choices with one answer',
            row: ONE_ANSWER_ROW,
            answerIt: () => choose('Partial refund'),
            body: { answer: 'Partial refund' },
        },
        {
            form: 'Choices with several answers',
            row: SEVERAL_ANSWERS_ROW,
            answerIt: () => {
                choose('Refund in full');
                choose('Store credit');
            },
            body: { answer: ['Refund in full', 'Store credit'] },
        },
        {
            form: 'Text',
            row: TEXT_ROW,
            answerIt: () => typeAnswer('Refund the shipping only'),
            body: { answer: 'Refund the shipping only' },
        },
    ])('sends the answer of a $form request, and nothing before there is one', ({ row, answerIt, body }) => {
        showOpen(row);

        submit();
        httpMock.expectNone(isDecide);

        answerIt();
        submit();

        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual(body);
    });

    it('sends no Text answer over 5000 characters, and sends one of 5000', () => {
        showOpen(TEXT_ROW);

        typeAnswer('x'.repeat(5001));
        submit();
        httpMock.expectNone(isDecide);

        typeAnswer('x'.repeat(5000));
        submit();
        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual({ answer: 'x'.repeat(5000) });
    });

    it('shows who decided first when the request is already decided, and moves the row to Decided', () => {
        button('Approve')!.click();
        fixture.detectChanges();

        httpMock.expectOne(isDecide).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'already_decided',
                        detail: 'This request is already decided.',
                        attr: null,
                        context: { status: 'approved', decided_by_display: 'Zoe Admin' },
                    },
                ],
            },
            { status: 409, statusText: 'Conflict' }
        );
        fixture.detectChanges();
        serveLists([], [DECIDED_BY_ANOTHER]);

        expect(toastTexts()).toContain('Zoe Admin');
        expect(button('Approve')).toBeUndefined();

        button('Decided')!.click();
        fixture.detectChanges();
        serveLists([], [DECIDED_BY_ANOTHER]);

        expect(element().textContent).toContain(OPEN_ROW.message);
        expect(element().textContent).toContain('Zoe Admin');
    });

    it('says the request timed out when the deadline beat the decision, not who decided it', () => {
        button('Approve')!.click();
        fixture.detectChanges();

        httpMock.expectOne(isDecide).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'already_decided',
                        detail: 'This request is already decided.',
                        attr: null,
                        context: { status: 'timed_out', decided_by_display: 'Timeout' },
                    },
                ],
            },
            { status: 409, statusText: 'Conflict' }
        );
        fixture.detectChanges();
        serveLists([], [{ ...OPEN_ROW, status: 'timed_out', decided_by_display: 'Timeout' }]);

        expect(toastTexts().toLowerCase()).toContain('timed out');
        expect(toastTexts()).not.toContain('decided by');
        expect(button('Approve')).toBeUndefined();
    });

    it('goes back to page 1 and reads it again once the last open row of page 2 is decided', () => {
        const pageSize = 20;
        const firstPage = Array.from({ length: pageSize }, (_, index) => ({
            ...OPEN_ROW,
            id: 100 + index,
            message: `Request ${index}`,
        }));
        const offsetOf = (request: HttpRequest<unknown>) => request.params.get('offset');
        // Reload the Open tab with one request more than a page holds.
        button('Decided')!.click();
        fixture.detectChanges();
        serveLists([], []);
        button('Open')!.click();
        fixture.detectChanges();
        httpMock.expectOne(isListRead).flush({ count: pageSize + 1, next: null, previous: null, results: firstPage });
        fixture.detectChanges();

        element().querySelector<HTMLElement>('[aria-label="Page 2"]')!.click();
        fixture.detectChanges();
        const secondPageRead = httpMock.expectOne(isListRead);
        expect(offsetOf(secondPageRead.request)).toBe(String(pageSize));
        secondPageRead.flush({ count: pageSize + 1, next: null, previous: null, results: [OPEN_ROW] });
        fixture.detectChanges();

        button('Approve')!.click();
        fixture.detectChanges();
        httpMock.expectOne(isDecide).flush({ ...OPEN_ROW, status: 'approved' });
        fixture.detectChanges();

        const reread = httpMock.expectOne(isListRead);
        expect(reread.request.params.get('status')).toBe('pending');
        expect(offsetOf(reread.request)).toBe('0');
        reread.flush({ count: pageSize, next: null, previous: null, results: firstPage });
        fixture.detectChanges();
        expect(element().textContent).toContain('Request 0');
    });
});
