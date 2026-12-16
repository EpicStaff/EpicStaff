import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Params, Router } from '@angular/router';
import { BehaviorSubject } from 'rxjs';

import { DashboardFiltersService } from './dashboard-filters.service';

// Fixed clock: so the default range is 2026-12-03 .. 2026-12-16.
const NOW = new Date('2026-12-16T12:00:00Z');

function isoRange(service: DashboardFiltersService): { from: string; to: string } {
    const { from, to } = service.filters();
    return { from: from.toISOString().slice(0, 10), to: to.toISOString().slice(0, 10) };
}

describe('DashboardFiltersService range from the URL', () => {
    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(NOW);
    });

    afterEach(() => {
        vi.useRealTimers();
    });

    function createService(params: Params): DashboardFiltersService {
        TestBed.configureTestingModule({
            providers: [
                DashboardFiltersService,
                { provide: Router, useValue: { navigate: vi.fn() } as unknown as Router },
                {
                    provide: ActivatedRoute,
                    useValue: {
                        queryParamMap: new BehaviorSubject(convertToParamMap(params)),
                    } as unknown as ActivatedRoute,
                },
            ],
        });
        return TestBed.inject(DashboardFiltersService);
    }

    it.each([
        ['from before 2000', { from: '0226-01-01', to: '2026-12-10' }],
        ['from the day before 2000', { from: '1999-12-31', to: '2026-12-10' }],
        ['to after 2099', { from: '2026-12-01', to: '2100-01-01' }],
        ['to far in the future', { from: '2026-12-01', to: '9999-01-01' }],
    ])('falls back to the last 14 days for %s', (_name, params) => {
        expect(isoRange(createService(params))).toEqual({ from: '2026-12-03', to: '2026-12-16' });
    });

    it.each([
        ['the permitted bounds', { from: '2000-01-01', to: '2099-12-31' }],
        ['a range ending in the future', { from: '2026-12-01', to: '2027-06-30' }],
        ['a range inside them', { from: '2026-11-01', to: '2026-12-10' }],
    ])('keeps %s', (_name, params) => {
        expect(isoRange(createService(params))).toEqual(params);
    });
});
