import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { MarketProposedKey, MarketSource } from '../../models/market.model';
import { buildErrorBody } from '../../testing/plugin-error-fixtures';
import { ACME_NEW_KEY, buildMarketProposedKey, buildMarketSource } from '../../testing/plugin-fixtures';
import {
    MARKET_KEY_NO_LONGER_PROPOSED,
    MarketKeyConfirmDialogComponent,
    MarketKeyConfirmDialogData,
    MarketKeyConfirmDialogResult,
} from './market-key-confirm-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const CONFIRM_URL = '/api/admin/plugin-market-sources/4/keys/confirm/';
const PROPOSED = buildMarketProposedKey();
const SOURCE = buildMarketSource({ proposed_keys: [PROPOSED] });

describe('MarketKeyConfirmDialogComponent', () => {
    let fixture: ComponentFixture<MarketKeyConfirmDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    /** What the dialog opens with; read once, when the component is created. */
    let dialogData: MarketKeyConfirmDialogData;
    let dialogRef: {
        close: Mock<(result?: MarketKeyConfirmDialogResult) => void>;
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

    /** What the facts list shows under a label. */
    function fact(label: string): string {
        const term = Array.from(element.querySelectorAll('dt')).find((candidate) => text(candidate) === label);
        return text(term?.nextElementSibling);
    }

    function region(name: string): HTMLElement | undefined {
        return Array.from(element.querySelectorAll<HTMLElement>('[aria-labelledby]')).find(
            (candidate) => text(element.querySelector(`#${candidate.getAttribute('aria-labelledby')}`)) === name
        );
    }

    function render(source: MarketSource = SOURCE, key: MarketProposedKey = PROPOSED): void {
        dialogData = { source, key };
        fixture = TestBed.createComponent(MarketKeyConfirmDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    function refuse(status: number, code: string, message: string): void {
        http.expectOne(CONFIRM_URL).flush(buildErrorBody(code, message), { status, statusText: 'Refused' });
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
            imports: [MarketKeyConfirmDialogComponent],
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

    // Nothing is confirmed before the click: no request may be left or sent unexpectedly.
    afterEach(() => {
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    it('shows the market, the new key in full, the key that endorsed it, and when to confirm it', () => {
        render();

        expect(fact('Market')).toBe('Acme market');
        expect(fact('Address')).toBe('https://market.acme.example/');
        expect(text(element.querySelector('.confirm-key__endorsement span'))).toBe(
            'Key id A1B2C3D4E5F60718, which this source trusts now'
        );
        expect(text(element.querySelector('.confirm-key__endorsing-fingerprint'))).toBe(
            'SHA256:47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU'
        );
        const key = text(region('New key fingerprint'));
        expect(key).toContain(ACME_NEW_KEY.fingerprint);
        expect(key).toContain(`Key id ${ACME_NEW_KEY.key_id}`);
        expect(text(element.querySelector('.confirm-key__public-key'))).toBe(ACME_NEW_KEY.public_key);
        expect(text(element.querySelector('.dialog-shell__body'))).toContain(
            "Confirm only if the market's operator gave you this exact fingerprint through a channel other than the " +
                'market. Once confirmed, EpicStaff accepts files and packages signed with this key from this market.'
        );
    });

    it.each<[string, MarketProposedKey, string]>([
        // The source retired the endorsing key since: its id is all that is left.
        [
            'a key the source no longer pins',
            buildMarketProposedKey({ endorsed_by_key_id: '9999888877776666' }),
            'Key id 9999888877776666, which this source no longer trusts',
        ],
        ['no key', buildMarketProposedKey({ endorsed_by_key_id: null }), 'No key this source trusts now'],
    ])('says the key was endorsed by %s', (_case, key, expected) => {
        render(SOURCE, key);

        expect(fact('Endorsed by')).toBe(expected);
    });

    it('confirms the full public key shown, and closes with the source as the server answered it', () => {
        render();

        click('Confirm key');

        const confirmation = http.expectOne(CONFIRM_URL);
        expect(confirmation.request.method).toBe('POST');
        expect(confirmation.request.body).toEqual({ public_key: ACME_NEW_KEY.public_key });
        const confirmed = buildMarketSource({
            proposed_keys: [],
            pinned_keys: [
                ...SOURCE.pinned_keys,
                {
                    key_id: ACME_NEW_KEY.key_id,
                    fingerprint: ACME_NEW_KEY.fingerprint,
                    pinned_at: '2026-11-20T10:00:00Z',
                    market_status: 'active',
                },
            ],
        });
        confirmation.flush(confirmed);

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith({ outcome: 'confirmed', source: confirmed });
    });

    it('never confirms on Enter: trusting a key takes a click', () => {
        render();

        element
            .querySelector('app-dialog-shell')!
            .dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Enter' }));
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        // afterEach: nothing was sent.
    });

    // The server answers 409 market_key_changed for two reasons; its own sentence says which.
    it.each<[string, string, string]>([
        [
            'the market no longer proposes the key',
            'The market does not propose key 0F1E2D3C4B5A6978 any more; reload the page and compare the fingerprint ' +
                'again.',
            'The market does not propose key 0F1E2D3C4B5A6978 any more; reload the page and compare the fingerprint ' +
                'again.',
        ],
        [
            'the source already pins as many keys as EpicStaff checks',
            'Key 0F1E2D3C4B5A6978 was not confirmed: this source already pins 32 keys, the most EpicStaff checks a ' +
                'market with. Remove the source and add it again.',
            'Key 0F1E2D3C4B5A6978 was not confirmed: this source already pins 32 keys, the most EpicStaff checks a ' +
                'market with. Remove the source and add it again.',
        ],
        ['the server gives no reason', '', MARKET_KEY_NO_LONGER_PROPOSED],
    ])('when %s, says so and offers to reload the list instead of confirming', (_case, serverMessage, expected) => {
        render();
        click('Confirm key');

        refuse(409, 'market_key_changed', serverMessage);

        expect(text(element.querySelector('[role="alert"]'))).toBe(expected);
        expect(button('Confirm key')).toBeUndefined();
        expect(dialogRef.close).not.toHaveBeenCalled();

        click('Reload the list');

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith({ outcome: 'stale' });
    });

    it('says why any other refusal happened, and lets Confirm be tried again', () => {
        render();
        click('Confirm key');

        refuse(404, 'market_source_not_found', 'Not found.');

        expect(text(element.querySelector('[role="alert"]'))).toBe(
            'This market source no longer exists. Reload the list.'
        );
        expect(button('Confirm key')!.disabled).toBe(false);
    });

    it('cannot be closed or confirmed twice while the confirmation is under way', () => {
        render();
        click('Confirm key');

        expect(button('Confirm key')!.disabled).toBe(true);
        click('Cancel');
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(dialogRef.close).not.toHaveBeenCalled();

        http.expectOne(CONFIRM_URL).flush(SOURCE);
    });

    it('closes with nothing on Cancel and on Escape', () => {
        render();

        click('Cancel');
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));

        expect(dialogRef.close.mock.calls.map(([result]) => result)).toEqual([undefined, undefined]);
    });

    it("shows the market's text as text, never as markup", () => {
        const markup = '<img src=x onerror=alert(1)>';
        render(buildMarketSource({ name: markup }), buildMarketProposedKey({ key_id: markup, fingerprint: markup }));

        expect(fact('Market')).toBe(markup);
        expect(text(region('New key fingerprint'))).toContain(markup);
        expect(element.querySelector('img')).toBeNull();
    });
});
