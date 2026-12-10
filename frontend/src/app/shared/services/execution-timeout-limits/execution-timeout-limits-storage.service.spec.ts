import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { computed } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { GetExecutionTimeoutLimitsResponse } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { AppStorageService } from '../app-storage.service';
import { provideSharedStorages } from '../shared-storages.providers';
import { executionTimeoutLimitsResponse, TEST_EXECUTION_TIMEOUT_LIMITS } from './execution-timeout-limits.testing';
import { ExecutionTimeoutLimitsStorageService } from './execution-timeout-limits-storage.service';

const LIMITS_URL = '/api/execution-timeout-limits/';
const RESPONSE = executionTimeoutLimitsResponse();

describe('ExecutionTimeoutLimitsStorageService', () => {
    let storage: ExecutionTimeoutLimitsStorageService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                ...provideSharedStorages(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        storage = TestBed.inject(ExecutionTimeoutLimitsStorageService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    async function loadWith(response: GetExecutionTimeoutLimitsResponse): Promise<void> {
        const loaded = firstValueFrom(storage.load());
        http.expectOne(LIMITS_URL).flush(response);
        await loaded;
    }

    it('asks the backend once for concurrent and later loads, and again after a failure', async () => {
        const failed = firstValueFrom(storage.load());
        http.expectOne(LIMITS_URL).flush(null, { status: 500, statusText: 'Server Error' });
        await expect(failed).rejects.toBeDefined();

        const first = firstValueFrom(storage.load());
        const second = firstValueFrom(storage.load());
        http.expectOne(LIMITS_URL).flush(RESPONSE);
        const later = await firstValueFrom(storage.load());

        expect(await first).toEqual(TEST_EXECUTION_TIMEOUT_LIMITS);
        expect(await second).toEqual(TEST_EXECUTION_TIMEOUT_LIMITS);
        expect(later).toEqual(TEST_EXECUTION_TIMEOUT_LIMITS);
        expect(storage.limits()).toEqual(TEST_EXECUTION_TIMEOUT_LIMITS);
    });

    it('forgets the limits on logout, so the next session asks the backend again', async () => {
        await loadWith(RESPONSE);

        TestBed.inject(AppStorageService).clearAll();

        expect(() => storage.limits()).toThrow(/not loaded/);
        await loadWith({ ...RESPONSE, max_seconds: 600 });
        expect(storage.limits().maxSeconds).toBe(600);
    });

    it('never makes a reactive reader depend on the limits, so clearing them re-runs nothing', async () => {
        await loadWith(RESPONSE);
        let runs = 0;
        const maximum = computed(() => {
            runs++;
            return storage.limits().maxSeconds;
        });
        expect(maximum()).toBe(3600);

        storage.clear();

        expect(maximum()).toBe(3600);
        expect(runs).toBe(1);
    });
});
