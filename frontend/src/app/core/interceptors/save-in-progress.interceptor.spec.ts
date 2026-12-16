import { HttpClient, HttpErrorResponse, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';

import { ToastService } from '../../services/notifications';
import { errorEnvelope } from '../../shared/testing/error-envelope.testing';
import { wasHandledByForbiddenInterceptor } from './forbidden-interceptor-handled.util';
import { saveInProgressInterceptor } from './save-in-progress.interceptor';

const SENTENCE = 'Another save in this organization is in progress. Try again in a moment.';

describe('saveInProgressInterceptor', () => {
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [provideHttpClient(withInterceptors([saveInProgressInterceptor])), provideHttpClientTesting()],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    function conflict(body: object): HttpErrorResponse[] {
        const errors: HttpErrorResponse[] = [];
        TestBed.inject(HttpClient)
            .patch('/api/flows/1/', {})
            .subscribe({ error: (error: HttpErrorResponse) => errors.push(error) });
        http.expectOne('/api/flows/1/').flush(body, { status: 409, statusText: 'Conflict' });
        return errors;
    }

    async function shownMessages(): Promise<string[]> {
        const toasts = await firstValueFrom(TestBed.inject(ToastService).toasts$);
        return toasts.map(({ message }) => message);
    }

    it('shows the server sentence once and marks the error as handled', async () => {
        const errors = conflict(errorEnvelope('org_save_in_progress', SENTENCE));

        expect(errors).toHaveLength(1);
        expect(wasHandledByForbiddenInterceptor(errors[0])).toBe(true);
        expect(await shownMessages()).toEqual([SENTENCE]);
    });

    it('leaves any other 409 to its caller', async () => {
        const errors = conflict(errorEnvelope('graph_version_conflict', 'Graph has been modified.'));

        expect(errors).toHaveLength(1);
        expect(wasHandledByForbiddenInterceptor(errors[0])).toBe(false);
        expect(await shownMessages()).toEqual([]);
    });
});
