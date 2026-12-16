import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { BehaviorSubject } from 'rxjs';

import { DashboardExportService } from '../../services/dashboard-export.service';
import { DashboardFiltersService } from '../../services/dashboard-filters.service';
import { DashboardToolbarComponent } from './dashboard-toolbar.component';

// Fixed clock: today is 16.12.2026 both locally and in UTC (except in UTC+12 and further east).
const NOW = new Date('2026-12-16T12:00:00Z');
const FIRST_PERMITTED_DAY = '01.01.2000';
const TODAY = '16.12.2026';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

type Field = 'from' | 'to';
const FIELD_INDEX: Record<Field, number> = { from: 0, to: 1 };

describe('DashboardToolbarComponent date fields', () => {
    let fixture: ComponentFixture<DashboardToolbarComponent>;
    let navigate: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(NOW);
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        navigate = vi.fn().mockResolvedValue(true);
        TestBed.configureTestingModule({
            imports: [DashboardToolbarComponent],
            providers: [
                DashboardFiltersService,
                { provide: Router, useValue: { navigate } as unknown as Router },
                {
                    provide: ActivatedRoute,
                    useValue: {
                        queryParamMap: new BehaviorSubject(convertToParamMap({})),
                    } as unknown as ActivatedRoute,
                },
                { provide: DashboardExportService, useValue: { canExport: () => false, export: vi.fn() } },
            ],
        });
        fixture = TestBed.createComponent(DashboardToolbarComponent);
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    function typeDate(field: Field, value: string): void {
        const inputs = fixture.nativeElement.querySelectorAll('app-date-picker input') as NodeListOf<HTMLInputElement>;
        const input = inputs[FIELD_INDEX[field]];
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function shownText(): string {
        return (fixture.nativeElement as HTMLElement).textContent ?? '';
    }

    function expectLimitsError(): void {
        expect(shownText()).toContain(FIRST_PERMITTED_DAY);
        expect(shownText()).toContain(TODAY);
    }

    const refusedDates = [
        ['year 0226', '01.01.0226'],
        ['the day before the first permitted day', '31.12.1999'],
        ['tomorrow', '17.12.2026'],
    ];

    describe.each<Field>(['from', 'to'])('%s field', (field) => {
        it.each(refusedDates)('refuses %s with an error naming both limits and keeps the range', (_name, value) => {
            typeDate(field, value);

            expectLimitsError();
            expect(navigate).not.toHaveBeenCalled();
        });

        it.each([
            ['the first permitted day', FIRST_PERMITTED_DAY, '2000-01-01'],
            ['today', TODAY, '2026-12-16'],
        ])('accepts %s without an error', (_name, value, iso) => {
            typeDate(field, value);

            expect(shownText()).not.toContain(FIRST_PERMITTED_DAY);
            expect(navigate).toHaveBeenCalledTimes(1);
            expect(navigate.mock.calls[0][1].queryParams[field]).toBe(iso);
        });

        it('clears the error once a permitted date is entered', () => {
            typeDate(field, '01.01.0226');
            expectLimitsError();

            typeDate(field, '10.12.2026');

            expect(shownText()).not.toContain(FIRST_PERMITTED_DAY);
            expect(navigate).toHaveBeenCalledTimes(1);
        });
    });
});
