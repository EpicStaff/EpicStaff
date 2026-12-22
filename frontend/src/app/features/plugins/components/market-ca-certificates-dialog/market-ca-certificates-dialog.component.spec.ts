import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { MarketCaCertificate, MarketSource } from '../../models/market.model';
import { buildErrorBody, buildProblemListErrorBody } from '../../testing/plugin-error-fixtures';
import { buildMarketSource, buildMarketSourceSync } from '../../testing/plugin-fixtures';
import {
    MarketCaCertificatesDialogComponent,
    MarketCaCertificatesDialogData,
} from './market-ca-certificates-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const SOURCE_URL = '/api/admin/plugin-market-sources/4/';
const PEM = '-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIUTEST\n-----END CERTIFICATE-----\n';
const CORP_ROOT: MarketCaCertificate = {
    fingerprint_sha256: 'a1'.repeat(32),
    subject: 'CN=Corp Root CA,O=Corp',
    expires_at: '2030-01-01T00:00:00Z',
};
const WITHOUT_CERTIFICATES = buildMarketSource({ internal_network: true });
const WITH_CERTIFICATES = buildMarketSource({ internal_network: true, internal_ca_certificates: [CORP_ROOT] });

describe('MarketCaCertificatesDialogComponent', () => {
    let fixture: ComponentFixture<MarketCaCertificatesDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogData: MarketCaCertificatesDialogData;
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

    function certificatesInput(): HTMLTextAreaElement {
        const label = Array.from(element.querySelectorAll('label')).find(
            (candidate) => text(candidate) === 'CA certificate (PEM)'
        )!;
        return element.querySelector<HTMLTextAreaElement>(`#${label.htmlFor}`)!;
    }

    function typeCertificates(value: string): void {
        certificatesInput().value = value;
        certificatesInput().dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function render(source: MarketSource): void {
        dialogData = { source };
        fixture = TestBed.createComponent(MarketCaCertificatesDialogComponent);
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
            imports: [MarketCaCertificatesDialogComponent],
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

    // No test may leave a request unanswered or send one it did not expect.
    afterEach(() => {
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    it.each<[string, MarketSource, string, string, string]>([
        ['without certificates', WITHOUT_CERTIFICATES, 'Add CA certificates to Acme market', 'Add certificates', ''],
        [
            'with certificates',
            WITH_CERTIFICATES,
            'Replace the CA certificates of Acme market',
            'Replace certificates',
            'The new certificates replace the current one.',
        ],
    ])('names what it does for a source %s', (_case, source, title, action, replaceNote) => {
        render(source);

        expect(text(element.querySelector('h2'))).toBe(title);
        expect(text(element.querySelector('.dialog-shell__body'))).toContain(
            'EpicStaff trusts these certificates, on top of the public ones, only when it reads ' +
                'https://market.acme.example/.'
        );
        if (replaceNote) expect(text(element.querySelector('.dialog-shell__body'))).toContain(replaceNote);
        else expect(text(element.querySelector('.dialog-shell__body'))).not.toContain('replace the');
        expect(button(action)!.disabled).toBe(true);
    });

    it('saves the certificates as pasted, and closes with the source the server answered', () => {
        const saved = buildMarketSource({
            ...WITH_CERTIFICATES,
            sync: buildMarketSourceSync({ activity: 'queued' }),
        });
        render(WITH_CERTIFICATES);
        typeCertificates('   ');
        expect(button('Replace certificates')!.disabled).toBe(true);

        typeCertificates(PEM);
        click('Replace certificates');

        const update = http.expectOne(SOURCE_URL);
        expect(update.request.method).toBe('PATCH');
        expect(update.request.body).toEqual({ internal_ca_certificates: PEM });
        update.flush(saved);

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith(saved);
        expect(certificatesInput().value).toBe('');
    });

    it.each([
        ['market_internal_ca_invalid', 'Certificate 1 (CN=Corp Root CA) expired on 2025-01-01T00:00:00+00:00.'],
        [
            'market_internal_ca_refused',
            'CA certificates are allowed only for a source on the internal network: set internal_network to true.',
        ],
    ])('shows a %s problem under the certificates, moves the focus there and stays open', async (code, problem) => {
        render(WITHOUT_CERTIFICATES);
        // Focus needs the dialog in the document.
        document.body.appendChild(element);
        typeCertificates(PEM);
        click('Add certificates');

        http.expectOne(SOURCE_URL).flush(buildProblemListErrorBody(code, [['internal_ca_certificates', problem]]), {
            status: 400,
            statusText: 'Bad Request',
        });
        fixture.detectChanges();
        await fixture.whenStable();

        expect(document.activeElement).toBe(certificatesInput());
        expect(certificatesInput().getAttribute('aria-invalid')).toBe('true');
        const describedBy = certificatesInput().getAttribute('aria-describedby')!.split(' ');
        expect(describedBy.map((id) => text(element.querySelector(`#${id}`)))).toContain(problem);
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(certificatesInput().value).toBe(PEM);
        element.remove();
    });

    it("says the server does not allow markets on the internal network, in the server's words", () => {
        const message =
            'Markets on the internal network are turned off on this server: the server administrator must set ' +
            'PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED (and PLUGINS_MARKET_INTERNAL_NETWORKS).';
        render(WITHOUT_CERTIFICATES);
        typeCertificates(PEM);
        click('Add certificates');

        http.expectOne(SOURCE_URL).flush(buildErrorBody('market_internal_network_disabled', message), {
            status: 400,
            statusText: 'Bad Request',
        });
        fixture.detectChanges();

        expect(text(element.querySelector('[role="alert"]'))).toBe(message);
        expect(certificatesInput().getAttribute('aria-invalid')).toBeNull();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('drops the certificates typed when it is closed without saving', () => {
        render(WITHOUT_CERTIFICATES);
        typeCertificates(PEM);

        click('Cancel');

        expect(dialogRef.close).toHaveBeenCalledExactlyOnceWith(undefined);
        expect(certificatesInput().value).toBe('');
    });
});
