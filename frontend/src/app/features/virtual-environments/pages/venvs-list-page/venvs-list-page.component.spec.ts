import { Dialog } from '@angular/cdk/dialog';
import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router, Routes } from '@angular/router';
import { ResourceCode } from '@shared/models';
import { NEVER } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { VenvDialogComponent } from '../../components/venv-dialog/venv-dialog.component';
import { Venv, VenvStatus } from '../../models/venv.model';
import { VenvsListPageComponent } from './venvs-list-page.component';

const API_URL = 'http://api/';
const SEARCH_DEBOUNCE_MS = 300;
const POLL_INTERVAL_MS = 2_000;

function venv(id: number, name: string, status: VenvStatus = 'completed'): Venv {
    return { id, name, libs: [], status, error: null, owner: null, created_at: null, is_favorite: false };
}

function page(venvs: Venv[]) {
    return { count: venvs.length, limit: 1000, offset: 0, next: null, previous: null, result: venvs };
}

describe('VenvsListPageComponent', () => {
    let fixture: ComponentFixture<VenvsListPageComponent>;
    let host: HTMLElement;
    let http: HttpTestingController;

    function listRequests(): HttpRequest<unknown>[] {
        return http.match((request) => request.url === `${API_URL}venvs/`).map((test) => test.request);
    }

    /** The one list request in flight, answered with `venvs`. */
    function answerList(venvs: Venv[]): HttpRequest<unknown> {
        const pending = http.match((request) => request.url === `${API_URL}venvs/`);
        expect(pending).toHaveLength(1);
        pending[0].flush(page(venvs));
        fixture.detectChanges();
        return pending[0].request;
    }

    function type(value: string): void {
        const field = host.querySelector<HTMLInputElement>('.search__input')!;
        field.value = value;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function renderedNames(): string[] {
        return Array.from(host.querySelectorAll('.venv-card__name')).map((node) => node.textContent!.trim());
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );

        TestBed.configureTestingModule({
            imports: [VenvsListPageComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });

        fixture = TestBed.createComponent(VenvsListPageComponent);
        host = fixture.nativeElement as HTMLElement;
        http = TestBed.inject(HttpTestingController);
        fixture.detectChanges();

        // The custom libraries tab loads its list with the page; these tests are about the venvs.
        for (const request of http.match((candidate) => candidate.url === `${API_URL}custom-libraries/`)) {
            request.flush(page([]));
        }
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('asks the backend once typing pauses and shows the venvs it answers with', () => {
        answerList([venv(1, 'alpha'), venv(2, 'beta')]);

        type('al');
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 1);
        type('alp');
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 1);
        expect(listRequests()).toHaveLength(0);

        vi.advanceTimersByTime(1);

        // The answer is rendered as it came: the narrowing is the backend's, not this component's.
        const request = answerList([venv(3, 'unrelated')]);
        expect(request.params.get('search')).toBe('alp');
        expect(renderedNames()).toEqual(['unrelated']);
    });

    it('sends the chosen sort order right away', () => {
        answerList([venv(1, 'alpha')]);

        Array.from(host.querySelectorAll<HTMLElement>('.menu-trigger'))
            .find((trigger) => !trigger.classList.contains('filter-trigger'))!
            .click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLElement>('.sort-menu .menu-item'))
            .find((item) => item.textContent!.includes('Z to A'))!
            .click();
        fixture.detectChanges();

        expect(answerList([venv(1, 'alpha')]).params.get('order')).toBe('name_desc');
    });

    it('asks the backend for the favorites only once the filter is saved', () => {
        answerList([venv(1, 'alpha')]);

        host.querySelector<HTMLElement>('.filter-trigger__toggle')!.click();
        fixture.detectChanges();
        document.querySelector<HTMLElement>('.filter-menu__item')!.click();
        fixture.detectChanges();
        // Ticking alone changes a draft: nothing is requested until Save changes.
        expect(http.match(() => true)).toHaveLength(0);

        Array.from(document.querySelectorAll<HTMLElement>('.filter-menu__footer button'))
            .find((button) => button.textContent!.includes('Save changes'))!
            .click();
        fixture.detectChanges();

        expect(answerList([venv(2, 'starred')]).params.get('is_favorite')).toBe('true');
    });

    it('fills the star before the request is answered, and empties it again when the request fails', () => {
        answerList([venv(1, 'alpha')]);

        host.querySelector<HTMLElement>('.venv-card__icon-btn[aria-label="Add to favorites"]')!.click();
        fixture.detectChanges();

        expect(host.querySelector('.venv-card__icon-btn--accent')).not.toBeNull();
        const request = http.expectOne({ method: 'POST', url: `${API_URL}venvs/1/favorite/` });
        request.flush(null, { status: 500, statusText: 'Server Error' });
        fixture.detectChanges();

        expect(host.querySelector('.venv-card__icon-btn--accent')).toBeNull();
    });

    it('keeps polling a building venv through the same search', () => {
        answerList([venv(1, 'alpha', 'processing')]);

        type('alp');
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
        answerList([venv(1, 'alpha', 'processing')]);

        vi.advanceTimersByTime(POLL_INTERVAL_MS);

        // A poll without the search would answer with every venv and undo the narrowing.
        expect(answerList([venv(1, 'alpha', 'completed')]).params.get('search')).toBe('alp');
    });
});

describe('VenvsListPageComponent remembered sort', () => {
    let http: HttpTestingController;

    beforeEach(() => {
        localStorage.clear();
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, setSuperadmin: vi.fn() },
                },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne(`${API_URL}profile/`).flush(memberOf(ORGANIZATION_A));
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    /** Opens the page and answers what it loads; returns the order the venvs list was requested in. */
    function openPage(): { fixture: ComponentFixture<VenvsListPageComponent>; order: string | null } {
        const fixture = TestBed.createComponent(VenvsListPageComponent);
        fixture.detectChanges();
        for (const request of http.match((candidate) => candidate.url === `${API_URL}custom-libraries/`)) {
            request.flush(page([]));
        }
        const list = http.expectOne((request) => request.url === `${API_URL}venvs/`);
        list.flush(page([]));
        fixture.detectChanges();
        return { fixture, order: list.request.params.get('order') };
    }

    it('opens with the sort I chose last time', () => {
        const { fixture } = openPage();
        const host = fixture.nativeElement as HTMLElement;
        Array.from(host.querySelectorAll<HTMLElement>('.menu-trigger'))
            .find((trigger) => !trigger.classList.contains('filter-trigger'))!
            .click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLElement>('.sort-menu .menu-item'))
            .find((item) => item.textContent!.includes('Z to A'))!
            .click();
        fixture.detectChanges();
        http.expectOne((request) => request.url === `${API_URL}venvs/`).flush(page([]));
        fixture.destroy();

        expect(openPage().order).toBe('name_desc');
    });
});

describe('VenvsListPageComponent permissions', () => {
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    function configure(can: (resource: ResourceCode) => boolean, routes: Routes = []): ReturnType<typeof vi.fn> {
        const openDialog = vi.fn(() => ({ closed: NEVER }));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter(routes),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: PermissionsService, useValue: { can, canAny: can } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: Dialog, useValue: { open: openDialog } },
            ],
        });
        return openDialog;
    }

    it.each([
        { canEdit: true, opens: 1 },
        { canEdit: false, opens: 0 },
    ])('opens the ?venvId= venv for editing $opens time(s) when canEdit is $canEdit', async ({ canEdit, opens }) => {
        const venvs = [venv(1, 'alpha'), venv(2, 'beta')];
        const openDialog = configure(() => canEdit);
        await TestBed.inject(Router).navigateByUrl('/?venvId=2');
        const fixture = TestBed.createComponent(VenvsListPageComponent);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url === `${API_URL}venvs/`)
            .flush(page(venvs));
        fixture.detectChanges();
        await fixture.whenStable();

        expect(openDialog).toHaveBeenCalledTimes(opens);
        if (opens) {
            expect(openDialog).toHaveBeenCalledWith(
                VenvDialogComponent,
                expect.objectContaining({ data: { venv: venvs[1] } })
            );
        }
    });

    it('neither shows nor fetches custom libraries for a caller who may not read them', () => {
        configure((resource) => resource !== ResourceCode.CustomLibraries);
        const fixture = TestBed.createComponent(VenvsListPageComponent);
        fixture.detectChanges();

        const tabs = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.tabs-left app-tab-button'));
        expect(tabs.some((tab) => tab.textContent!.includes('Custom Libraries'))).toBe(false);
        expect(
            TestBed.inject(HttpTestingController).match((request) => request.url === `${API_URL}custom-libraries/`)
        ).toHaveLength(0);
    });

    it('drops ?venvId= from the URL without cancelling a navigation the user starts while the list loads', async () => {
        let letThrough: (allowed: boolean) => void = () => undefined;
        // held at its guard until the list has loaded: a sidenav click that is still on its way
        const openDialog = configure(
            () => true,
            [
                {
                    path: 'slow',
                    canActivate: [() => new Promise<boolean>((resolve) => (letThrough = resolve))],
                    children: [],
                },
            ]
        );
        const router = TestBed.inject(Router);
        await router.navigateByUrl('/?venvId=2');
        TestBed.createComponent(VenvsListPageComponent).detectChanges();
        await new Promise((resolve) => setTimeout(resolve));
        expect(router.url).toBe('/');

        const navigation = router.navigateByUrl('/slow');
        await new Promise((resolve) => setTimeout(resolve));
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url === `${API_URL}venvs/`)
            .flush(page([venv(1, 'alpha'), venv(2, 'beta')]));
        letThrough(true);

        expect(await navigation).toBe(true);
        expect(router.url).toBe('/slow');
        expect(openDialog).toHaveBeenCalledOnce();
    });
});
