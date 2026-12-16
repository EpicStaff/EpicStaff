import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { BehaviorSubject } from 'rxjs';

import { DashboardExportService } from '../../services/dashboard-export.service';
import { DashboardFiltersService } from '../../services/dashboard-filters.service';
import { DashboardToolbarComponent } from './dashboard-toolbar.component';

// Fixed clock: the default range ends today, 16.12.2026.
const NOW = new Date('2026-12-16T12:00:00Z');
const FIRST_PERMITTED_DAY = '01.01.2000';
const LAST_PERMITTED_DAY = '31.12.2099';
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

    function inputOf(field: Field): HTMLInputElement {
        const inputs = fixture.nativeElement.querySelectorAll('app-date-picker input') as NodeListOf<HTMLInputElement>;
        return inputs[FIELD_INDEX[field]];
    }

    function leaveField(field: Field): void {
        inputOf(field).dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    function pressEnter(field: Field): void {
        inputOf(field).dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        fixture.detectChanges();
    }

    function typeDate(field: Field, value: string): void {
        const input = inputOf(field);
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function shownText(): string {
        return (fixture.nativeElement as HTMLElement).textContent ?? '';
    }

    function expectLimitsError(): void {
        expect(shownText()).toContain(FIRST_PERMITTED_DAY);
        expect(shownText()).toContain(LAST_PERMITTED_DAY);
    }

    const refusedDates = [
        ['year 0226', '01.01.0226'],
        ['the day before the first permitted day', '31.12.1999'],
        ['the day after the last permitted day', '01.01.2100'],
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
            ['tomorrow', '17.12.2026', '2026-12-17'],
            ['the last permitted day', LAST_PERMITTED_DAY, '2099-12-31'],
        ])('accepts %s without an error', (_name, value, iso) => {
            typeDate(field, value);

            expect(shownText()).not.toContain(FIRST_PERMITTED_DAY);
            expect(navigate).toHaveBeenCalledTimes(1);
            const { queryParams } = navigate.mock.calls[0][1];
            expect(queryParams[field]).toBe(iso);
            // A start date after the current end moves the end along with it.
            if (field === 'from' && iso > '2026-12-16') expect(queryParams.to).toBe(iso);
        });

        it.each([
            ['an incomplete date', '16.12.20'],
            ['an empty value', ''],
        ])('shows the limits error for %s only once the field is left', (_name, value) => {
            typeDate(field, value);
            expect(shownText()).not.toContain(FIRST_PERMITTED_DAY);

            leaveField(field);

            expectLimitsError();
            expect(navigate).not.toHaveBeenCalled();
        });

        it('shows the limits error when Enter is pressed on an incomplete date', () => {
            typeDate(field, '16.12.20');

            pressEnter(field);

            expectLimitsError();
            expect(navigate).not.toHaveBeenCalled();
        });

        it('refuses an impossible date with the limits error', () => {
            typeDate(field, '31.02.2026');

            expectLimitsError();
            expect(navigate).not.toHaveBeenCalled();
        });

        it('shows no error when a valid permitted value is left', () => {
            typeDate(field, '10.12.2026');
            leaveField(field);

            expect(shownText()).not.toContain(FIRST_PERMITTED_DAY);
        });

        it('clears the error left by an incomplete date once a permitted date is typed', () => {
            typeDate(field, '16.12.20');
            leaveField(field);
            expectLimitsError();

            typeDate(field, '10.12.2026');

            expect(shownText()).not.toContain(FIRST_PERMITTED_DAY);
            expect(navigate).toHaveBeenCalledTimes(1);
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
