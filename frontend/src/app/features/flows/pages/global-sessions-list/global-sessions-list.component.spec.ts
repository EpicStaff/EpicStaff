import { HttpRequest, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { GraphSessionStatus } from '@shared/models';
import { throwError } from 'rxjs';

import { forbiddenInterceptor } from '../../../../core/interceptors/forbidden.interceptor';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { GraphSessionLight } from '../../services/flows-sessions.service';
import { GlobalSessionsListComponent } from './global-sessions-list.component';

function session(id: number): GraphSessionLight {
    return {
        id,
        graph_id: 7,
        graph_name: 'Orders',
        status: GraphSessionStatus.ENDED,
        status_updated_at: '2026-10-01T10:00:00Z',
        created_at: '2026-10-01T10:00:00Z',
        finished_at: '2026-10-01T10:01:00Z',
        trigger: null,
    };
}

function sessions(fromId: number, toId: number): GraphSessionLight[] {
    return Array.from({ length: toId - fromId + 1 }, (_, index) => session(fromId + index));
}

// jsdom has no ResizeObserver; the confirmation dialog's buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('GlobalSessionsListComponent bulk delete', () => {
    let fixture: ComponentFixture<GlobalSessionsListComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                // the real forbidden interceptor, so a 403 is toasted exactly as in the app
                provideHttpClient(withInterceptors([forbiddenInterceptor])),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true } as unknown as PermissionsService,
                },
                {
                    // the reload of the user after a 403 fails, so the interceptor does not navigate
                    provide: ProfileService,
                    useValue: {
                        reloadCurrentUser: () => throwError(() => new Error('offline')),
                        // Nobody signed in: dates show in the browser's zone.
                        currentUserSignal: signal(null),
                    } as unknown as ProfileService,
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(GlobalSessionsListComponent);
        fixture.detectChanges();
        http.expectOne((request) => request.url === '/api/graph-light/').flush({ count: 0, next: null, results: [] });
    });

    afterEach(() => {
        // destroy first: it stops the background refresh before verify() checks for open requests
        fixture.destroy();
        vi.unstubAllGlobals();
        http.verify();
    });

    /** Answers the pending page request and returns the offset it asked for. */
    function respondWithSessions(page: GraphSessionLight[], totalCount = page.length): string | null {
        fixture.detectChanges();
        const request = http.expectOne((pending) => pending.method === 'GET' && pending.url === '/api/sessions/');
        request.flush({ count: totalCount, results: page });
        fixture.detectChanges();
        return request.request.params.get('offset');
    }

    function clickRowDelete(id: number): void {
        const row = host().querySelector(`#session-checkbox-${id}`)!.closest('tr')!;
        row.querySelector<HTMLButtonElement>('button[aria-label="Delete session"]')!.click();
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function tickSession(id: number): void {
        host().querySelector<HTMLInputElement>(`#session-checkbox-${id} input`)!.click();
        fixture.detectChanges();
    }

    function clickDeleteSelected(): void {
        host().querySelector<HTMLButtonElement>('.delete-btn')!.click();
        fixture.detectChanges();
    }

    /** The native button a user presses; a click on the `app-button` host fires even while it is disabled. */
    function clickDialogButton(selector: '.confirm-button' | '.cancel-button'): void {
        document.querySelector<HTMLButtonElement>(`.dialog-container ${selector} button`)!.click();
        fixture.detectChanges();
    }

    function isBulkDelete(request: HttpRequest<unknown>): boolean {
        return request.method === 'POST' && request.url === '/api/sessions/bulk_delete/';
    }

    it('deletes the selected sessions only after the user confirms', () => {
        fixture.detectChanges();
        http.expectOne((pending) => pending.method === 'GET' && pending.url === '/api/sessions/').flush({
            count: 3,
            results: [session(1), session(2), session(3)],
        });
        fixture.detectChanges();
        tickSession(1);
        tickSession(3);

        clickDeleteSelected();
        clickDialogButton('.cancel-button');
        http.expectNone(isBulkDelete);

        clickDeleteSelected();
        clickDialogButton('.confirm-button');
        const request = http.expectOne(isBulkDelete);
        expect(request.request.body).toEqual({ ids: [1, 3] });
        request.flush({ deleted: 2, ids: [1, 3] });
        fixture.detectChanges();
        http.expectOne((pending) => pending.method === 'GET' && pending.url === '/api/sessions/').flush({
            count: 1,
            results: [session(2)],
        });
    });

    it('deletes a single session from its row only after the user confirms', () => {
        respondWithSessions(sessions(1, 3));

        clickRowDelete(3);
        http.expectNone(isBulkDelete);

        clickDialogButton('.confirm-button');
        const request = http.expectOne(isBulkDelete);
        expect(request.request.body).toEqual({ ids: [3] });
        request.flush({ deleted: 1, ids: [3] });
        respondWithSessions(sessions(1, 2));
    });

    it('goes back a page after deleting the only session on the last page', () => {
        // page 1 of 11 sessions shows 10; go to page 2, which holds only session 11
        expect(respondWithSessions(sessions(1, 10), 11)).toBe('0');
        host()
            .querySelectorAll<HTMLButtonElement>('.page-btn')
            .forEach((button) => button.textContent!.trim() === '2' && button.click());
        expect(respondWithSessions([session(11)], 11)).toBe('10');

        clickRowDelete(11);
        clickDialogButton('.confirm-button');
        http.expectOne(isBulkDelete).flush({ deleted: 1, ids: [11] });

        expect(respondWithSessions(sessions(1, 10), 10)).toBe('0');
    });

    describe('export', () => {
        function expectExportJob(): TestRequest {
            return http.expectOne(
                (request) => request.method === 'POST' && request.url === '/api/sessions/export-jobs/'
            );
        }

        it('exports the selected sessions as one background job in the format picked from the menu', () => {
            respondWithSessions(sessions(1, 3));
            tickSession(2);

            host().querySelector<HTMLButtonElement>('.adb__chevron')!.click();
            fixture.detectChanges();
            Array.from(document.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item'))
                .find((item) => item.textContent!.trim() === 'Export as CSV')!
                .click();

            expect(expectExportJob().request.body).toEqual({ ids: [2], export_format: 'csv' });
        });

        it('exports every session as JSON when none is selected', () => {
            respondWithSessions(sessions(1, 3));

            host().querySelector<HTMLButtonElement>('.adb__main')!.click();

            expect(expectExportJob().request.body).toEqual({ export_format: 'json' });
        });
    });
});
