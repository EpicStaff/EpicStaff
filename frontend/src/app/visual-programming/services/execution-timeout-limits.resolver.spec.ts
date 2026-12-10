import { TestBed } from '@angular/core/testing';
import { ActivatedRouteSnapshot, RedirectCommand, Router, RouterStateSnapshot } from '@angular/router';
import { ExecutionTimeoutLimits } from '@shared/models';
import { ExecutionTimeoutLimitsApiService, ExecutionTimeoutLimitsStorageService } from '@shared/services';
import { firstValueFrom, Observable, throwError } from 'rxjs';

import { ToastService } from '../../services/notifications';
import { executionTimeoutLimitsResolver } from './execution-timeout-limits.resolver';

describe('executionTimeoutLimitsResolver', () => {
    let getExecutionTimeoutLimits: ReturnType<typeof vi.fn>;
    let toast: { error: ReturnType<typeof vi.fn> };

    beforeEach(() => {
        getExecutionTimeoutLimits = vi.fn();
        toast = { error: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                { provide: ExecutionTimeoutLimitsApiService, useValue: { getExecutionTimeoutLimits } },
                { provide: ToastService, useValue: toast },
            ],
        });
    });

    function resolve(): Promise<ExecutionTimeoutLimits | RedirectCommand> {
        const result = TestBed.runInInjectionContext(() =>
            executionTimeoutLimitsResolver({} as ActivatedRouteSnapshot, {} as RouterStateSnapshot)
        ) as Observable<ExecutionTimeoutLimits | RedirectCommand>;
        return firstValueFrom(result);
    }

    it('tells the user and goes back to the flow list when the limits cannot be loaded', async () => {
        getExecutionTimeoutLimits.mockReturnValue(throwError(() => new Error('offline')));

        const result = await resolve();

        expect(result).toBeInstanceOf(RedirectCommand);
        expect(TestBed.inject(Router).serializeUrl((result as RedirectCommand).redirectTo)).toBe('/flows');
        expect(toast.error).toHaveBeenCalledOnce();
        expect(() => TestBed.inject(ExecutionTimeoutLimitsStorageService).limits()).toThrow(/not loaded/);
    });
});
