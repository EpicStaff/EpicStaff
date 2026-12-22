import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { getDebugNode } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NgControl } from '@angular/forms';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { MarketSource } from '../../models/market.model';
import { buildErrorBody } from '../../testing/plugin-error-fixtures';
import { buildMarketSource, buildMarketSourceSync } from '../../testing/plugin-fixtures';
import { READ_TOKEN_PROBLEMS } from '../../utils/market-read-token.util';
import { MarketReadTokenDialogComponent, MarketReadTokenDialogData } from './market-read-token-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const TOKEN_URL = '/api/admin/plugin-market-sources/4/read-token/';
/** A made-up read token, built so it is plainly not a credential: 23 characters, ending in `test`. */
const TOKEN = 'rt-' + 'test'.repeat(5);
/** 18 November 2026, 9:30 in the browser's own time zone, so the date shown is the same in every zone. */
const SET_AT = new Date(2026, 10, 18, 9, 30).toISOString();
const WITHOUT_TOKEN = buildMarketSource({ access: 'token' });
const WITH_TOKEN = buildMarketSource({
    access: 'token',
    read_token: { configured: true, tail: 'x9Qa', set_at: SET_AT },
});

describe('MarketReadTokenDialogComponent', () => {
    let fixture: ComponentFixture<MarketReadTokenDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    /** What the dialog opens with; read once, when the component is created. */
    let dialogData: MarketReadTokenDialogData;
    let dialogRef: {
        close: Mock<(result?: MarketSource) => void>;
        keydownEvents: Subject<KeyboardEvent>;
        backdropClick: Subject<MouseEvent>;
    };

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function button(label: string): HTMLButtonElement | undefined {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        );
    }

    function click(label: string): void {
        button(label)!.click();
        fixture.detectChanges();
    }

    /** The token field, found by its label. */
    function tokenInput(): HTMLInputElement {
        const label = Array.from(element.querySelectorAll('label')).find(
            (candidate) => text(candidate) === 'New read token'
        )!;
        return element.querySelector<HTMLInputElement>(`#${label.htmlFor}`)!;
    }

    function typeToken(value: string): void {
        tokenInput().value = value;
        tokenInput().dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** Enter in the token field, as the dialog sees it. */
    function pressEnter(): void {
        const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        tokenInput().dispatchEvent(event);
        dialogRef.keydownEvents.next(event);
        fixture.detectChanges();
    }

    function render(source: MarketSource): void {
        dialogData = { source };
        fixture = TestBed.createComponent(MarketReadTokenDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = {
            close: vi.fn(),
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
        TestBed.configureTestingModule({
            imports: [MarketReadTokenDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useFactory: () => dialogData },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    it.each<[string, MarketSource, string, string]>([
        ['without a token', WITHOUT_TOKEN, 'Add a read token to Acme market', 'Add token'],
        ['with a token', WITH_TOKEN, 'Replace the read token of Acme market', 'Replace token'],
    ])('names what it does for a source %s', (_case, source, title, action) => {
        render(source);

        expect(text(element.querySelector('h2'))).toBe(title);
        expect(button(action)).toBeDefined();
        expect(tokenInput().type).toBe('password');
        expect(tokenInput().autocomplete).toBe('off');
        expect(tokenInput().value).toBe('');
    });

    it('names the current token only by its last 4 characters and when it was set', () => {
        render(WITH_TOKEN);

        expect(text(element.querySelector('.read-token__current'))).toBe(
            'The current token ends with …x9Qa; it was set on Nov 18, 2026, 9:30:00 AM. The new one replaces it.'
        );
    });

    it('says nothing of a current token when the source has none', () => {
        render(WITHOUT_TOKEN);

        expect(element.querySelector('.read-token__current')).toBeNull();
    });

    it('saves the token, trimmed, and closes with the source as the server answered it, its sync queued', () => {
        render(WITH_TOKEN);
        typeToken(`  ${TOKEN}\n`);

        click('Replace token');

        const request = http.expectOne(TOKEN_URL);
        expect(request.request.method).toBe('PUT');
        expect(request.request.body).toEqual({ read_token: TOKEN });
        const saved = buildMarketSource({
            ...WITH_TOKEN,
            read_token: { configured: true, tail: 'test', set_at: '2026-11-20T10:00:00Z' },
            sync: buildMarketSourceSync({ activity: 'queued' }),
        });
        request.flush(saved);
        fixture.detectChanges();

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith(saved);
        expect(tokenInput().value).toBe('');
    });

    it('saves on Enter', () => {
        render(WITHOUT_TOKEN);
        typeToken(TOKEN);

        pressEnter();

        http.expectOne({ url: TOKEN_URL, method: 'PUT' }).flush(WITH_TOKEN);
        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith(WITH_TOKEN);
    });

    it('waits for a token before saving', () => {
        render(WITHOUT_TOKEN);

        expect(button('Add token')!.disabled).toBe(true);
        typeToken('   ');
        expect(button('Add token')!.disabled).toBe(true);
        pressEnter();
        // afterEach: nothing was sent.
    });

    it.each([
        ['too short', 'rt_short', READ_TOKEN_PROBLEMS.tooShort],
        ['too long', 'a'.repeat(1025), READ_TOKEN_PROBLEMS.tooLong],
        ['with a character outside the alphabet', 'rt_9f8e7d6c5b4a3928170!', READ_TOKEN_PROBLEMS.characters],
    ])('says why a token %s is refused, without repeating it, and saves nothing', (_case, typed, problem) => {
        render(WITHOUT_TOKEN);

        typeToken(typed);

        const field = element.querySelector('app-market-read-token-field')!;
        expect(text(field)).toContain(problem);
        expect(text(field)).not.toContain(typed);
        expect(tokenInput().getAttribute('aria-invalid')).toBe('true');
        expect(tokenInput().getAttribute('aria-describedby')).toContain('market-read-token-value-problem');
        expect(button('Add token')!.disabled).toBe(true);
        pressEnter();
        // afterEach: nothing was sent.
    });

    // The token is cleared once the request ends, whatever the answer: it is typed again rather than kept.
    it('says why the token was refused, and clears it', () => {
        render(WITH_TOKEN);
        typeToken(TOKEN);
        click('Replace token');

        http.expectOne(TOKEN_URL).flush(buildErrorBody('market_source_not_found', 'Not found.'), {
            status: 404,
            statusText: 'Not Found',
        });
        fixture.detectChanges();

        expect(text(element.querySelector('[role="alert"]'))).toBe(
            'This market source no longer exists. Reload the list.'
        );
        expect(tokenInput().value).toBe('');
        expect(button('Replace token')!.disabled).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('cannot be closed while saving', () => {
        render(WITHOUT_TOKEN);
        typeToken(TOKEN);
        click('Add token');

        click('Cancel');
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(dialogRef.close).not.toHaveBeenCalled();

        http.expectOne(TOKEN_URL).flush(WITH_TOKEN);
    });

    it('clears the token and closes with nothing on Cancel', () => {
        render(WITHOUT_TOKEN);
        typeToken(TOKEN);

        click('Cancel');
        fixture.detectChanges();

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith();
        expect(tokenInput().value).toBe('');
    });

    // Esc closes through the dialog frame, not Cancel: the token goes when the closed dialog is destroyed.
    it('drops the token once the dialog that Escape closed with nothing is destroyed', () => {
        render(WITHOUT_TOKEN);
        typeToken(TOKEN);
        const token = getDebugNode(tokenInput())!.injector.get(NgControl).control!;

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
        fixture.destroy();

        expect(dialogRef.close.mock.calls).toEqual([[undefined]]);
        expect(token.value ?? '').toBe('');
    });

    it("shows the source's name as text, never as markup", () => {
        const markup = '<img src=x onerror=alert(1)>';
        render(buildMarketSource({ name: markup }));

        expect(text(element.querySelector('h2'))).toBe(`Add a read token to ${markup}`);
        expect(element.querySelector('img')).toBeNull();
    });
});
