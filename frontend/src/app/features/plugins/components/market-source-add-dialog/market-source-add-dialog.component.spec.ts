import { DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { getDebugNode } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NgControl } from '@angular/forms';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { MarketListedKey, MarketSource } from '../../models/market.model';
import { buildErrorBody, buildProblemListErrorBody } from '../../testing/plugin-error-fixtures';
import {
    ACME_NEW_KEY,
    buildMarketListedKey,
    buildMarketSource,
    buildMarketSourcePreview,
    buildRotatingMarketSourcePreview,
} from '../../testing/plugin-fixtures';
import { READ_TOKEN_PROBLEMS } from '../../utils/market-read-token.util';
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
/** A made-up read token, built so it is plainly not a credential: 23 characters, ending in `test`. */
const TOKEN = 'rt-' + 'test'.repeat(5);
/** What every check and addition sends for a market on the public internet. */
const PUBLIC_NETWORK = { internal_network: false, internal_ca_certificates: null };
const ACCESS_DENIED_MESSAGE =
    'https://market.acme.example/market.json answered HTTP 401: this market is private and needs a read token.';

describe('MarketSourceAddDialogComponent', () => {
    let fixture: ComponentFixture<MarketSourceAddDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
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

    /** The read token field, found by its label; `null` while it is not shown. */
    function tokenInput(): HTMLInputElement | null {
        const label = Array.from(element.querySelectorAll('label')).find((candidate) =>
            text(candidate).startsWith('Read token')
        );
        return label ? element.querySelector<HTMLInputElement>(`#${label.htmlFor}`) : null;
    }

    function typeToken(value: string): void {
        const input = tokenInput()!;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function denyAccess(request: ReturnType<HttpTestingController['expectOne']>): void {
        request.flush(buildErrorBody('market_access_denied', ACCESS_DENIED_MESSAGE, { type: 'server_error' }), {
            status: 502,
            statusText: 'Bad Gateway',
        });
        fixture.detectChanges();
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
        dialogRef = {
            close: vi.fn(),
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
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
        expect(preview.request.body).toEqual({ url: 'https://market.acme.example/', ...PUBLIC_NETWORK });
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
        expect(text(element.querySelector('.dialog-shell__body'))).not.toContain("you'll be asked to confirm");
        expect(tokenInput()).toBeNull();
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
            ...PUBLIC_NETWORK,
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

        http.expectOne(PREVIEW_URL).flush(buildErrorBody(code, serverMessage), { status, statusText: 'Refused' });
        fixture.detectChanges();

        expect(alertText()).toBe(expected);
        expect(urlInput()).not.toBeNull();
        expect(button('Check market')!.disabled).toBe(false);
    });

    it('lists the problems of market files that do not follow the protocol', () => {
        typeUrl('https://market.acme.example/');
        click('Check market');

        http.expectOne(PREVIEW_URL).flush(
            buildProblemListErrorBody(
                'market_invalid',
                [['market.json.protocol', 'Input should be 1']],
                'server_error'
            ),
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

        http.expectOne(SOURCES_URL).flush(buildErrorBody('market_key_changed', 'Key changed.'), {
            status: 409,
            statusText: 'Conflict',
        });
        fixture.detectChanges();

        expect(alertText()).toBe(PLUGIN_ERROR_MESSAGES.market_key_changed);
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(button('Back')!.disabled).toBe(false);
    });

    describe('a private market', () => {
        it('asks for the read token when the market refuses the check, with the reason, and focuses the field', async () => {
            document.body.appendChild(element);
            typeUrl('https://market.acme.example/');
            expect(tokenInput()).toBeNull();

            click('Check market');
            denyAccess(http.expectOne(PREVIEW_URL));
            await fixture.whenStable();

            expect(alertText()).toBe(ACCESS_DENIED_MESSAGE);
            expect(tokenInput()!.type).toBe('password');
            expect(tokenInput()!.autocomplete).toBe('off');
            expect(tokenInput()!.getAttribute('spellcheck')).toBe('false');
            expect(document.activeElement).toBe(tokenInput());
            expect(urlInput()!.value).toBe('https://market.acme.example/');
            element.remove();
        });

        it('sends the token, trimmed, with the check and with Add source, and drops it once added', () => {
            typeUrl('https://market.acme.example/');
            click('The market is private? Enter its read token');
            typeToken(`  ${TOKEN}\n`);

            click('Check market');
            const preview = http.expectOne(PREVIEW_URL);
            expect(preview.request.body).toEqual({
                url: 'https://market.acme.example/',
                read_token: TOKEN,
                ...PUBLIC_NETWORK,
            });
            preview.flush(buildMarketSourcePreview({ access: 'token' }));
            fixture.detectChanges();

            click('Add source');
            const create = http.expectOne(SOURCES_URL);
            expect(create.request.body).toEqual({
                url: 'https://market.acme.example/',
                public_key: PREVIEW.signing_key.public_key,
                read_token: TOKEN,
                ...PUBLIC_NETWORK,
            });
            const created = buildMarketSource({ access: 'token' });
            create.flush(created, { status: 201, statusText: 'Created' });
            fixture.detectChanges();

            expect(dialogRef.close).toHaveBeenCalledWith(created);
            expect(tokenInput()!.value).toBe('');
        });

        it('waits for the token before adding a market that says it is private', () => {
            typeUrl('https://market.acme.example/');
            click('Check market');
            // Its market.json is public, but it says the rest needs a token.
            http.expectOne(PREVIEW_URL).flush(buildMarketSourcePreview({ access: 'token' }));
            fixture.detectChanges();

            expect(text(element.querySelector('#market-source-private'))).toContain(
                'This market is private: only holders of its read token may read it.'
            );
            expect(button('Add source')!.disabled).toBe(true);
            click('Add source');
            http.expectNone({ method: 'POST', url: SOURCES_URL });

            typeToken(TOKEN);
            expect(button('Add source')!.disabled).toBe(false);
            click('Add source');

            expect(http.expectOne(SOURCES_URL).request.body).toEqual({
                url: 'https://market.acme.example/',
                public_key: PREVIEW.signing_key.public_key,
                read_token: TOKEN,
                ...PUBLIC_NETWORK,
            });
        });

        it('asks for the token when the market turns private between the check and Add source', () => {
            reachFingerprintStep();

            click('Add source');
            denyAccess(http.expectOne(SOURCES_URL));

            expect(alertText()).toBe(ACCESS_DENIED_MESSAGE);
            expect(tokenInput()).not.toBeNull();
            expect(dialogRef.close).not.toHaveBeenCalled();

            // Sending again without a token would only be refused again.
            expect(button('Add source')!.disabled).toBe(true);
            click('Add source');
            http.expectNone({ method: 'POST', url: SOURCES_URL });

            typeToken(TOKEN);
            click('Add source');

            expect(http.expectOne(SOURCES_URL).request.body).toEqual({
                url: 'https://market.acme.example/',
                public_key: PREVIEW.signing_key.public_key,
                read_token: TOKEN,
                ...PUBLIC_NETWORK,
            });
        });

        it.each([
            ['too short', 'rt_short', READ_TOKEN_PROBLEMS.tooShort],
            ['with a space', 'rt_9f8e7d6c 5b4a39281706', READ_TOKEN_PROBLEMS.characters],
        ])('says why a token %s is refused, without repeating it, and sends nothing', (_case, typed, problem) => {
            typeUrl('https://market.acme.example/');
            click('The market is private? Enter its read token');

            typeToken(typed);

            const field = element.querySelector('app-market-read-token-field')!;
            expect(text(field)).toContain(problem);
            expect(text(field)).not.toContain(typed);
            expect(tokenInput()!.getAttribute('aria-invalid')).toBe('true');
            expect(button('Check market')!.disabled).toBe(true);
            pressEnter(urlInput()!);
            // afterEach: no preview was sent.
        });

        it('drops the token when the dialog closes with Cancel', () => {
            typeUrl('https://market.acme.example/');
            click('The market is private? Enter its read token');
            typeToken(TOKEN);

            click('Cancel');
            fixture.detectChanges();

            expect(dialogRef.close).toHaveBeenCalledWith(undefined);
            expect(tokenInput()!.value).toBe('');
        });

        // Esc closes through the dialog frame, not Cancel: the token goes when the closed dialog is destroyed.
        it('drops the token once the dialog that Escape closed is destroyed', () => {
            typeUrl('https://market.acme.example/');
            click('The market is private? Enter its read token');
            typeToken(TOKEN);
            const token = getDebugNode(tokenInput())!.injector.get(NgControl).control!;

            dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
            fixture.destroy();

            expect(dialogRef.close.mock.calls).toEqual([[undefined]]);
            expect(token.value ?? '').toBe('');
        });

        it('never shows the token as text', () => {
            typeUrl('https://market.acme.example/');
            click('The market is private? Enter its read token');
            typeToken(TOKEN);
            click('Check market');
            http.expectOne(PREVIEW_URL).flush(buildMarketSourcePreview({ access: 'token' }));
            fixture.detectChanges();

            expect(element.textContent).not.toContain(TOKEN);
        });
    });

    describe('other keys the market lists', () => {
        const SECOND_NEW_KEY = buildMarketListedKey({
            key_id: '1122334455667788',
            public_key: 'RWSIdmVUQzIhEP/u3cy7qpmId2ZVRDMiEQDv3sy7qpmIdw==',
            fingerprint: 'SHA256:Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe9Dc8Ba7Zy6',
        });

        it.each<[string, MarketListedKey[], string, string]>([
            [
                'replacing its key with one key',
                [buildMarketListedKey({ status: 'retiring' }), ACME_NEW_KEY],
                'New key',
                "This market is replacing this key with the key below. After adding, you'll be asked to confirm the " +
                    'new key.',
            ],
            [
                'replacing its key with two keys',
                [buildMarketListedKey({ status: 'retiring' }), ACME_NEW_KEY, SECOND_NEW_KEY],
                'New keys',
                "This market is replacing this key with the keys below. After adding, you'll be asked to confirm each " +
                    'new key.',
            ],
            [
                'listing another active key',
                [buildMarketListedKey(), ACME_NEW_KEY],
                'Another key',
                "The market also lists the key below. After adding, you'll be asked to confirm it; until then " +
                    'EpicStaff trusts only the key above.',
            ],
            [
                'listing two other active keys',
                [buildMarketListedKey(), ACME_NEW_KEY, SECOND_NEW_KEY],
                'Other keys',
                "The market also lists the keys below. After adding, you'll be asked to confirm each one; until then " +
                    'EpicStaff trusts only the key above.',
            ],
        ])("names the keys of a market %s, and says they'll be asked for after adding", (_case, keys, title, lead) => {
            typeUrl('https://market.acme.example/');
            click('Check market');
            http.expectOne(PREVIEW_URL).flush(buildMarketSourcePreview({ signing_keys: keys }));
            fixture.detectChanges();

            const notice = region(title)!;
            expect(text(notice.querySelector('.add-source__other-keys-lead'))).toBe(lead);
            // The signer is not listed again: only the keys adding proposes.
            const fingerprints = Array.from(notice.querySelectorAll('.add-source__other-key-fingerprint'));
            expect(fingerprints.map((item) => text(item))).toEqual(keys.slice(1).map((key) => key.fingerprint));
            expect(text(notice)).toContain(`Key id ${keys[1].key_id}`);
        });

        it('adds only the signing key, whatever else the market lists', () => {
            typeUrl('https://market.acme.example/');
            click('Check market');
            http.expectOne(PREVIEW_URL).flush(buildRotatingMarketSourcePreview());
            fixture.detectChanges();

            click('Add source');

            expect(http.expectOne(SOURCES_URL).request.body).toEqual({
                url: 'https://market.acme.example/',
                public_key: PREVIEW.signing_key.public_key,
                ...PUBLIC_NETWORK,
            });
        });
    });

    describe('a market on the internal network', () => {
        const PEM = '-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIUTEST\n-----END CERTIFICATE-----\n';
        const SWITCH_OFF_MESSAGE =
            'Markets on the internal network are turned off on this server: the server administrator must set ' +
            'PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED (and PLUGINS_MARKET_INTERNAL_NETWORKS).';

        function networkLabel(): HTMLLabelElement {
            return Array.from(element.querySelectorAll('label')).find(
                (candidate) => text(candidate) === 'This market is on our internal network'
            )!;
        }

        function networkCheckbox(): HTMLInputElement {
            return networkLabel().querySelector<HTMLInputElement>('input[type="checkbox"]')!;
        }

        /** What the checkbox's description says, part by part. */
        function networkDescription(): string[] {
            return networkCheckbox()
                .getAttribute('aria-describedby')!
                .split(' ')
                .map((id) => text(element.querySelector(`#${id}`)));
        }

        function toggleNetwork(): void {
            networkCheckbox().click();
            fixture.detectChanges();
        }

        /** The certificates field, found by its label; `null` while it is not shown. */
        function certificatesInput(): HTMLTextAreaElement | null {
            const label = Array.from(element.querySelectorAll('label')).find(
                (candidate) => text(candidate) === 'CA certificate (PEM), optional'
            );
            return label ? element.querySelector<HTMLTextAreaElement>(`#${label.htmlFor}`) : null;
        }

        function typeCertificates(value: string): void {
            const input = certificatesInput()!;
            input.value = value;
            input.dispatchEvent(new Event('input'));
            fixture.detectChanges();
        }

        /** What the field's description says: its hint, then what is wrong with it. */
        function certificatesDescription(): string {
            const ids = certificatesInput()!.getAttribute('aria-describedby')!.split(' ');
            return ids.map((id) => text(element.querySelector(`#${id}`))).join(' | ');
        }

        /** A refusal of the certificates, the problem named at their field as the server sends it. */
        function certificatesRefusal(code: string, problem: string): object {
            return buildProblemListErrorBody(code, [['internal_ca_certificates', problem]]);
        }

        function refuseCheck(body: object): void {
            http.expectOne(PREVIEW_URL).flush(body, { status: 400, statusText: 'Bad Request' });
            fixture.detectChanges();
        }

        it('says what the mark is for, and asks for certificates only once it is ticked', () => {
            expect(networkCheckbox().checked).toBe(false);
            expect(networkDescription()).toEqual([
                'Only for a market inside your company network. The server administrator must allow such markets first.',
            ]);
            expect(certificatesInput()).toBeNull();

            toggleNetwork();

            expect(certificatesInput()!.value).toBe('');
            expect(certificatesDescription()).toBe(
                "Paste the certificate authority that signed the market's HTTPS certificate, in PEM format. " +
                    'EpicStaff trusts it for this market only.'
            );
        });

        it('checks and adds the market with the mark and the certificates as pasted', () => {
            typeUrl('https://market.corp.example/');
            toggleNetwork();
            typeCertificates(PEM);
            click('Check market');

            const preview = http.expectOne(PREVIEW_URL);
            expect(preview.request.body).toEqual({
                url: 'https://market.corp.example/',
                internal_network: true,
                internal_ca_certificates: PEM,
            });
            preview.flush(buildMarketSourcePreview({ url: 'https://market.corp.example/' }));
            fixture.detectChanges();
            expect(fact('Network')).toBe('Internal network');

            click('Add source');

            expect(http.expectOne(SOURCES_URL).request.body).toEqual({
                url: 'https://market.corp.example/',
                public_key: PREVIEW.signing_key.public_key,
                internal_network: true,
                internal_ca_certificates: PEM,
            });
        });

        it.each([
            ['left empty', ''],
            ['only blank lines', '\n  \n'],
        ])('sends no certificates when the field is %s', (_case, typed) => {
            typeUrl('https://market.corp.example/');
            toggleNetwork();
            typeCertificates(typed);
            click('Check market');

            expect(http.expectOne(PREVIEW_URL).request.body).toEqual({
                url: 'https://market.corp.example/',
                internal_network: true,
                internal_ca_certificates: null,
            });
        });

        it('drops the certificates typed when the mark is taken off, and sends neither', () => {
            typeUrl('https://market.acme.example/');
            toggleNetwork();
            typeCertificates(PEM);

            toggleNetwork();

            expect(certificatesInput()).toBeNull();
            click('Check market');
            const preview = http.expectOne(PREVIEW_URL);
            expect(preview.request.body).toEqual({ url: 'https://market.acme.example/', ...PUBLIC_NETWORK });
            preview.flush(PREVIEW);
            fixture.detectChanges();
            expect(fact('Network')).toBe('');

            click('Back');
            toggleNetwork();
            expect(certificatesInput()!.value).toBe('');
        });

        it('says at the checkbox that the server does not allow markets on the internal network', () => {
            typeUrl('https://market.corp.example/');
            toggleNetwork();
            click('Check market');

            refuseCheck(buildErrorBody('market_internal_network_disabled', SWITCH_OFF_MESSAGE));

            expect(Array.from(element.querySelectorAll('[role="alert"]')).map((alert) => text(alert))).toEqual([
                SWITCH_OFF_MESSAGE,
            ]);
            expect(networkDescription()).toEqual([
                'Only for a market inside your company network. The server administrator must allow such markets first.',
                SWITCH_OFF_MESSAGE,
            ]);
            expect(urlInput()!.value).toBe('https://market.corp.example/');

            toggleNetwork();
            expect(element.querySelector('[role="alert"]')).toBeNull();
            expect(networkDescription()).toHaveLength(1);
        });

        it.each([
            [
                'market_internal_ca_invalid',
                "Certificate 1 (CN=market.corp.example) is not a CA certificate (basicConstraints CA:TRUE); give the CA that issued the market's certificate, not the market's certificate itself.",
            ],
            ['market_internal_ca_invalid', 'Certificate 1 (CN=Corp Root CA) expired on 2025-01-01T00:00:00+00:00.'],
            [
                'market_internal_ca_invalid',
                'The CA certificates must be PEM blocks only (-----BEGIN CERTIFICATE----- ... -----END CERTIFICATE-----), with nothing else around them.',
            ],
            ['market_internal_ca_invalid', '11 certificates were given; a source keeps at most 10.'],
            ['market_internal_ca_invalid', 'The CA certificates are longer than 64 KiB.'],
            [
                'market_internal_ca_refused',
                'CA certificates are allowed only for a source on the internal network: set internal_network to true.',
            ],
        ])('shows a %s problem under the certificates and moves the focus there: %s', async (code, problem) => {
            // Focus needs the dialog in the document.
            document.body.appendChild(element);
            typeUrl('https://market.corp.example/');
            toggleNetwork();
            typeCertificates(PEM);
            click('Check market');

            refuseCheck(certificatesRefusal(code, problem));
            await fixture.whenStable();

            expect(document.activeElement).toBe(certificatesInput());
            expect(certificatesInput()!.getAttribute('aria-invalid')).toBe('true');
            expect(certificatesDescription()).toContain(` | ${problem}`);

            typeCertificates(`${PEM}\n`);
            expect(certificatesInput()!.getAttribute('aria-invalid')).toBeNull();
            element.remove();
        });

        it('keeps a problem with another field in the error box, the certificates unmarked', () => {
            typeUrl('market.corp.example');
            toggleNetwork();
            typeCertificates(PEM);
            click('Check market');

            refuseCheck(buildErrorBody('invalid', 'Enter a valid URL.', { attr: 'url' }));

            expect(text(element.querySelector('[role="alert"] span'))).toBe(PLUGIN_ERROR_MESSAGES.invalid);
            expect(Array.from(element.querySelectorAll('[role="alert"] li')).map((item) => text(item))).toEqual([
                'url: Enter a valid URL.',
            ]);
            expect(certificatesInput()!.getAttribute('aria-invalid')).toBeNull();
        });

        it('lists a problem with the certificates in the error box once past the address step', () => {
            const problem = 'Certificate 1 (CN=Corp Root CA) expired on 2026-11-25T00:00:00+00:00.';
            typeUrl('https://market.corp.example/');
            toggleNetwork();
            typeCertificates(PEM);
            click('Check market');
            http.expectOne(PREVIEW_URL).flush(PREVIEW);
            fixture.detectChanges();

            click('Add source');
            http.expectOne(SOURCES_URL).flush(certificatesRefusal('market_internal_ca_invalid', problem), {
                status: 400,
                statusText: 'Bad Request',
            });
            fixture.detectChanges();

            expect(text(element.querySelector('[role="alert"] span'))).toBe(
                PLUGIN_ERROR_MESSAGES.market_internal_ca_invalid
            );
            expect(Array.from(element.querySelectorAll('[role="alert"] li')).map((item) => text(item))).toEqual([
                `internal_ca_certificates: ${problem}`,
            ]);
            expect(dialogRef.close).not.toHaveBeenCalled();
        });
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
