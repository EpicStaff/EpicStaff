import { DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { MarketSource } from '../../models/market.model';
import { buildMarketSource, buildMarketSourcePreview } from '../../testing/plugin-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import { MarketSourceAddDialogComponent } from './market-source-add-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const PREVIEW_URL = '/api/admin/plugin-market-sources/preview/';
const SOURCES_URL = '/api/admin/plugin-market-sources/';
const PREVIEW = buildMarketSourcePreview();

describe('MarketSourceAddDialogComponent', () => {
    let fixture: ComponentFixture<MarketSourceAddDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock<(result?: MarketSource) => void>; keydownEvents: Subject<KeyboardEvent> };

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

    /** The address field, found by its label. */
    function urlInput(): HTMLInputElement | null {
        const label = Array.from(element.querySelectorAll('label')).find(
            (candidate) => text(candidate) === 'Market address'
        );
        return label ? element.querySelector<HTMLInputElement>(`#${label.htmlFor}`) : null;
    }

    /** What the facts list shows under a label (Market, Address…). */
    function fact(label: string): string {
        const term = Array.from(element.querySelectorAll('dt')).find((candidate) => text(candidate) === label);
        return text(term?.nextElementSibling);
    }

    /** A region, found by its accessible name. */
    function region(name: string): HTMLElement | undefined {
        return Array.from(element.querySelectorAll<HTMLElement>('[aria-labelledby]')).find(
            (candidate) => text(element.querySelector(`#${candidate.getAttribute('aria-labelledby')}`)) === name
        );
    }

    function typeUrl(value: string): void {
        const input = urlInput()!;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function pressEnter(target: HTMLElement): void {
        const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        target.dispatchEvent(event);
        dialogRef.keydownEvents.next(event);
        fixture.detectChanges();
    }

    function alertText(): string {
        return text(element.querySelector('[role="alert"]'));
    }

    /** Types the address, checks it and lets the market answer with `PREVIEW`. */
    function reachFingerprintStep(typed = 'https://market.acme.example/'): void {
        typeUrl(typed);
        click('Check market');
        http.expectOne(PREVIEW_URL).flush(PREVIEW);
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), keydownEvents: new Subject<KeyboardEvent>() };
        TestBed.configureTestingModule({
            imports: [MarketSourceAddDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DialogRef, useValue: dialogRef },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(MarketSourceAddDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    });

    // No test may leave a request unanswered or send one it did not expect: nothing is created before Add source.
    afterEach(() => {
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            // A failed verify must not leave the module standing for the next test.
            TestBed.resetTestingModule();
        }
    });

    it('checks the typed address only once one is typed', () => {
        expect(button('Check market')!.disabled).toBe(true);

        typeUrl('   ');
        expect(button('Check market')!.disabled).toBe(true);

        typeUrl('  https://market.acme.example/  ');
        click('Check market');

        const preview = http.expectOne(PREVIEW_URL);
        expect(preview.request.method).toBe('POST');
        expect(preview.request.body).toEqual({ url: 'https://market.acme.example/' });
        preview.flush(PREVIEW);
    });

    it('shows who the market is and the fingerprint of its key, and creates nothing yet', () => {
        reachFingerprintStep();

        expect(fact('Market')).toBe('Acme market');
        expect(fact('Address')).toBe('https://market.acme.example/');
        const key = text(region('Signing key fingerprint'));
        expect(key).toContain('SHA256:47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU');
        expect(key).toContain('Key id A1B2C3D4E5F60718');
        expect(key).toContain('Compare this fingerprint with the one the market publishes');
        expect(element.querySelector('[role="alert"]')).toBeNull();
        expect(button('Add source')!.disabled).toBe(false);
        expect(urlInput()).toBeNull();
        http.expectNone({ method: 'POST', url: SOURCES_URL });
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('adds the market with the address and key exactly as the preview answered them', () => {
        const preview = buildMarketSourcePreview({ url: 'https://market.acme.example/catalog/' });
        const created = buildMarketSource({ url: 'https://market.acme.example/catalog/' });
        typeUrl('https://MARKET.acme.example/catalog');
        click('Check market');
        http.expectOne(PREVIEW_URL).flush(preview);
        fixture.detectChanges();

        click('Add source');

        const create = http.expectOne(SOURCES_URL);
        expect(create.request.method).toBe('POST');
        expect(create.request.body).toEqual({
            url: 'https://market.acme.example/catalog/',
            public_key: 'RWQBAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4fICEiIw==',
        });
        create.flush(created, { status: 201, statusText: 'Created' });

        expect(dialogRef.close).toHaveBeenCalledWith(created);
    });

    it('goes back to the address as typed and drops the preview', () => {
        reachFingerprintStep('https://market.acme.example');

        click('Back');

        expect(urlInput()!.value).toBe('https://market.acme.example');
        expect(button('Add source')).toBeUndefined();
        expect(region('Signing key fingerprint')).toBeUndefined();
    });

    it('moves the focus to the fingerprint once the market is read, and back to the address on Back', async () => {
        // Focus needs the dialog in the document.
        document.body.appendChild(element);

        reachFingerprintStep();
        await fixture.whenStable();

        expect(document.activeElement).toBe(region('Signing key fingerprint'));

        click('Back');
        await fixture.whenStable();

        expect(document.activeElement).toBe(urlInput());
        element.remove();
    });

    it('says a private market cannot be added yet, and does not add it', () => {
        typeUrl('https://market.acme.example/');
        click('Check market');
        http.expectOne(PREVIEW_URL).flush(buildMarketSourcePreview({ access: 'token' }));
        fixture.detectChanges();

        expect(alertText()).toContain("EpicStaff can't read private markets yet, so this market can't be added.");
        expect(button('Add source')!.disabled).toBe(true);

        click('Add source');

        http.expectNone({ method: 'POST', url: SOURCES_URL });
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('checks the address on Enter, but never adds the market on Enter', () => {
        typeUrl('https://market.acme.example/');
        pressEnter(urlInput()!);
        http.expectOne(PREVIEW_URL).flush(PREVIEW);
        fixture.detectChanges();

        pressEnter(region('Signing key fingerprint')!);

        expect(button('Add source')).toBeDefined();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it.each([
        ['market_signature_invalid', 502, 'Signature does not verify.', PLUGIN_ERROR_MESSAGES.market_signature_invalid],
        ['market_file_too_large', 502, 'market.json is over 64 KiB.', PLUGIN_ERROR_MESSAGES.market_file_too_large],
        [
            'market_unreachable',
            502,
            'The market redirected to https://market.acme.example/v2/; add that address instead.',
            'The market redirected to https://market.acme.example/v2/; add that address instead.',
        ],
        ['market_url_refused', 400, 'Only https addresses can be added.', 'Only https addresses can be added.'],
        ['market_source_exists', 409, 'Already added.', PLUGIN_ERROR_MESSAGES.market_source_exists],
    ])('says why a %s market cannot be read, and stays on the address', (code, status, serverMessage, expected) => {
        typeUrl('https://market.acme.example/');
        click('Check market');

        http.expectOne(PREVIEW_URL).flush(
            { status_code: status, code, message: serverMessage },
            { status, statusText: 'Refused' }
        );
        fixture.detectChanges();

        expect(alertText()).toBe(expected);
        expect(urlInput()).not.toBeNull();
        expect(button('Check market')!.disabled).toBe(false);
    });

    it('lists the problems of market files that do not follow the protocol', () => {
        typeUrl('https://market.acme.example/');
        click('Check market');

        http.expectOne(PREVIEW_URL).flush(
            {
                status_code: 502,
                code: 'market_invalid',
                message: 'Invalid market.',
                errors: [{ loc: 'market.json.protocol', message: 'Input should be 1' }],
            },
            { status: 502, statusText: 'Bad Gateway' }
        );
        fixture.detectChanges();

        expect(text(element.querySelector('[role="alert"] span'))).toBe(
            "The market's files do not follow the market protocol."
        );
        expect(Array.from(element.querySelectorAll('[role="alert"] li')).map((item) => text(item))).toEqual([
            'market.json.protocol: Input should be 1',
        ]);
    });

    it('keeps the dialog open with the reason when the market changed its key since the preview', () => {
        reachFingerprintStep();
        click('Add source');

        http.expectOne(SOURCES_URL).flush(
            { status_code: 409, code: 'market_key_changed', message: 'Key changed.' },
            { status: 409, statusText: 'Conflict' }
        );
        fixture.detectChanges();

        expect(alertText()).toBe(PLUGIN_ERROR_MESSAGES.market_key_changed);
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(button('Back')!.disabled).toBe(false);
    });

    it('says the market became private when the server refuses to add it, and stays open', () => {
        reachFingerprintStep();
        click('Add source');

        http.expectOne(SOURCES_URL).flush(
            {
                status_code: 400,
                code: 'market_private_unsupported',
                message:
                    "This market is private: only holders of its read token may read it. EpicStaff can't read " +
                    'private markets yet.',
            },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(alertText()).toBe(PLUGIN_ERROR_MESSAGES.market_private_unsupported);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('cannot be closed while the market is being read', () => {
        typeUrl('https://market.acme.example/');
        click('Check market');

        click('Cancel');
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(dialogRef.close).not.toHaveBeenCalled();

        http.expectOne(PREVIEW_URL).flush(PREVIEW);
    });
});
