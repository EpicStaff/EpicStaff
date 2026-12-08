import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { activeOrgInterceptor } from '../../../core/interceptors/active-org.interceptor';
import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { API_URL } from '../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../services/config';
import { SpendingLimitsTabComponent } from './spending-limits-tab.component';

const SPEND_URL = '/api/organizations/spend/';
const ACTIVE_ORG = 7;

function period(name: string, starts: string, resets: string, limit: string | null) {
    return {
        period: name,
        starts_at: starts,
        resets_at: resets,
        spent_usd: '12.000000',
        limit_usd: limit,
        used_fraction: limit === null ? null : 0.1,
        state: limit === null ? 'none' : 'ok',
    };
}

const SPEND = {
    limits: { day: '50.00', week: null, month: '500.00', year: null },
    periods: [
        period('day', '2026-12-09T00:00:00Z', '2026-12-10T00:00:00Z', '50.00'),
        period('week', '2026-12-07T00:00:00Z', '2026-12-14T00:00:00Z', null),
        period('month', '2026-12-01T00:00:00Z', '2027-01-01T00:00:00Z', '500.00'),
        period('year', '2026-01-01T00:00:00Z', '2027-01-01T00:00:00Z', null),
    ],
};

// jsdom has no ResizeObserver; the shared button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SpendingLimitsTabComponent', () => {
    let fixture: ComponentFixture<SpendingLimitsTabComponent>;
    let http: HttpTestingController;
    let load: TestRequest;

    /** The row of one period: the largest element around its limit field that holds no other field. */
    function rowOf(periodLabel: string): HTMLElement {
        const host: HTMLElement = fixture.nativeElement;
        const rows = Array.from(host.querySelectorAll<HTMLInputElement>('input')).map((input) => {
            let row: HTMLElement = input;
            while (
                row.parentElement &&
                row.parentElement !== host &&
                row.parentElement.querySelectorAll('input').length === 1
            ) {
                row = row.parentElement;
            }
            return row;
        });
        const matching = rows.filter((row) => row.textContent?.includes(periodLabel));
        expect(matching.length, `one row for ${periodLabel}`).toBe(1);
        return matching[0];
    }

    function type(periodLabel: string, value: string): void {
        const input = rowOf(periodLabel).querySelector('input') as HTMLInputElement;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    function save(): void {
        const buttons = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('button'));
        const saveButton = buttons.find((button) => button.textContent?.trim() === 'Save');
        expect(saveButton, 'the Save button').toBeDefined();
        saveButton!.click();
        fixture.detectChanges();
    }

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                // The real interceptor: the endpoint learns the organisation only from its header.
                provideHttpClient(withInterceptors([activeOrgInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: PermissionsService, useValue: { isSuperadmin: false } },
            ],
        });
        TestBed.inject(ActiveOrgService).set(ACTIVE_ORG);
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(SpendingLimitsTabComponent);
        fixture.detectChanges();
        load = http.expectOne({ method: 'GET', url: SPEND_URL });
        load.flush(SPEND);
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    });

    afterEach(() => {
        TestBed.inject(ActiveOrgService).clear();
        vi.unstubAllGlobals();
    });

    it('reads and saves the limits of the active organisation', () => {
        type('Weekly', '100');
        save();

        const update = http.expectOne({ method: 'PATCH', url: SPEND_URL });
        expect(load.request.headers.get('X-Organization-Id')).toBe(String(ACTIVE_ORG));
        expect(update.request.headers.get('X-Organization-Id')).toBe(String(ACTIVE_ORG));
    });

    it('sends only the changed periods: a cleared limit as null and a new one with two decimals', () => {
        type('Daily', '');
        type('Weekly', '100');
        save();

        const request = http.expectOne({ method: 'PATCH', url: SPEND_URL });
        expect(request.request.body).toEqual({ limits: { day: null, week: '100.00' } });
    });

    it('shows a refused limit under the field of its period', () => {
        const serverReason = 'Ensure this value is less than or equal to 999999999.99.';
        type('Weekly', '100');
        save();

        http.expectOne({ method: 'PATCH', url: SPEND_URL }).flush(
            {
                type: 'client_error',
                errors: [{ code: 'max_value', detail: serverReason, attr: 'limits.week', context: null }],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(rowOf('Weekly').textContent).toContain(serverReason);
        expect(rowOf('Daily').textContent).not.toContain(serverReason);

        type('Weekly', '200');
        expect(rowOf('Weekly').textContent).not.toContain(serverReason);
    });

    it('never sends a negative limit', () => {
        type('Daily', '-5');
        save();

        for (const request of http.match({ method: 'PATCH', url: SPEND_URL })) {
            expect(String(request.request.body.limits.day)).not.toMatch(/^-/);
        }
    });
});
