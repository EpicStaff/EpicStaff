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
import { CustomLibrary } from '../../models/custom-library.model';
import { Venv, VenvStatus } from '../../models/venv.model';
import { VenvsListPageComponent } from './venvs-list-page.component';

const API_URL = 'http://api/';
const SEARCH_DEBOUNCE_MS = 300;
const POLL_INTERVAL_MS = 2_000;

function venv(id: number, name: string, status: VenvStatus = 'completed'): Venv {
    return { id, name, libs: [], status, error: null, owner: null, created_at: null, is_favorite: false };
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
        pending[0].flush({ count: venvs.length, limit: 1000, offset: 0, next: null, previous: null, result: venvs });
        fixture.detectChanges();
        return pending[0].request;
    }

    function type(value: string): void {
        const field = host.querySelector<HTMLInputElement>('.search__input')!;
        field.value = value;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** The card's favorite button, named by the label it carries while unstarred. */
    function star(): HTMLElement {
        return host.querySelector<HTMLElement>('.venv-card__icon-btn[aria-label="Add to favorites"]')!;
    }

    function openFilterMenu(): void {
        host.querySelector<HTMLElement>('.filter-trigger__toggle')!.click();
        fixture.detectChanges();
    }

    function openSortMenu(): void {
        Array.from(host.querySelectorAll<HTMLElement>('.menu-trigger'))
            .find((trigger) => !trigger.classList.contains('filter-trigger'))!
            .click();
        fixture.detectChanges();
    }

    /** A row of the sort menu, named by part of its label. */
    function menuItem(label: string): HTMLElement {
        return Array.from(document.querySelectorAll<HTMLElement>('.sort-menu .menu-item')).find((item) =>
            item.textContent!.includes(label)
        )!;
    }

    /** A button of the filter panel's footer, named by its caption. */
    function footerButton(caption: string): HTMLElement {
        return Array.from(document.querySelectorAll<HTMLElement>('.filter-menu__footer button')).find((button) =>
            button.textContent!.includes(caption)
        )!;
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
            request.flush({ count: 0, limit: 1000, offset: 0, next: null, previous: null, result: [] });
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

        // The answer is rendered as it came: a name the search term is not even part of stays
        // on the page, because the narrowing is the backend's and not this component's.
        const request = answerList([venv(3, 'unrelated')]);
        expect(request.params.get('search')).toBe('alp');
        expect(renderedNames()).toEqual(['unrelated']);
    });

    it('sends the chosen sort order right away', () => {
        answerList([venv(1, 'alpha')]);

        openSortMenu();
        menuItem('Z to A').click();
        fixture.detectChanges();

        expect(answerList([venv(1, 'alpha')]).params.get('order')).toBe('name_desc');
    });

    it('asks the backend for the favorites only once the filter is saved', () => {
        answerList([venv(1, 'alpha')]);

        openFilterMenu();
        document.querySelector<HTMLElement>('.filter-menu__item')!.click();
        fixture.detectChanges();
        // Ticking alone changes a draft: nothing is requested until Save changes.
        expect(http.match(() => true)).toHaveLength(0);

        footerButton('Save changes').click();
        fixture.detectChanges();

        expect(answerList([venv(2, 'starred')]).params.get('is_favorite')).toBe('true');
    });

    it('applies nothing when the filter panel is cancelled', () => {
        answerList([venv(1, 'alpha')]);

        openFilterMenu();
        document.querySelector<HTMLElement>('.filter-menu__item')!.click();
        fixture.detectChanges();
        footerButton('Cancel').click();
        fixture.detectChanges();

        expect(http.match(() => true)).toHaveLength(0);
        expect(host.querySelector('.filter-count')).toBeNull();
    });

    it('fills the star before the request is answered', () => {
        answerList([venv(1, 'alpha')]);

        star().click();
        fixture.detectChanges();

        expect(host.querySelector('.venv-card__icon-btn--accent')).not.toBeNull();
        const request = http.expectOne(`${API_URL}venvs/1/favorite/`);
        expect(request.request.method).toBe('POST');
        request.flush(null);
    });

    it('empties the star again when the request fails', () => {
        answerList([venv(1, 'alpha')]);

        star().click();
        fixture.detectChanges();
        http.expectOne(`${API_URL}venvs/1/favorite/`).flush(null, { status: 500, statusText: 'Server Error' });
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

    /** Opens the page and answers what it loads; returns the venvs list request it sent. */
    function openPage(): { fixture: ComponentFixture<VenvsListPageComponent>; order: string | null } {
        const fixture = TestBed.createComponent(VenvsListPageComponent);
        fixture.detectChanges();
        for (const request of http.match((candidate) => candidate.url === `${API_URL}custom-libraries/`)) {
            request.flush({ count: 0, limit: 1000, offset: 0, next: null, previous: null, result: [] });
        }
        const list = http.expectOne((request) => request.url === `${API_URL}venvs/`);
        list.flush({ count: 0, limit: 1000, offset: 0, next: null, previous: null, result: [] });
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
        http.expectOne((request) => request.url === `${API_URL}venvs/`).flush({
            count: 0,
            limit: 1000,
            offset: 0,
            next: null,
            previous: null,
            result: [],
        });
        fixture.destroy();

        expect(openPage().order).toBe('name_desc');
    });
});

describe('VenvsListPageComponent ?venvId= deep link', () => {
    const VENVS = [venv(1, 'alpha'), venv(2, 'beta')];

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

    function configure(canEdit: boolean, routes: Routes = []): ReturnType<typeof vi.fn> {
        const openDialog = vi.fn(() => ({ closed: NEVER }));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter(routes),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: PermissionsService, useValue: { can: () => canEdit, canAny: () => canEdit } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: Dialog, useValue: { open: openDialog } },
            ],
        });
        return openDialog;
    }

    function answerList(): void {
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url === `${API_URL}venvs/`)
            .flush({ count: 2, limit: 1000, offset: 0, next: null, previous: null, result: VENVS });
    }

    async function openAt(
        url: string,
        canEdit: boolean
    ): Promise<{ fixture: ComponentFixture<VenvsListPageComponent>; openDialog: ReturnType<typeof vi.fn> }> {
        const openDialog = configure(canEdit);
        await TestBed.inject(Router).navigateByUrl(url);
        const fixture = TestBed.createComponent(VenvsListPageComponent);
        fixture.detectChanges();
        answerList();
        fixture.detectChanges();
        await fixture.whenStable();
        return { fixture, openDialog };
    }

    it('opens the venv as a card click does', async () => {
        const { openDialog } = await openAt('/?venvId=2', true);

        expect(openDialog).toHaveBeenCalledExactlyOnceWith(
            VenvDialogComponent,
            expect.objectContaining({ data: { venv: VENVS[1] } })
        );
    });

    it('focuses the card instead, for a viewer who cannot edit venvs', async () => {
        const { fixture, openDialog } = await openAt('/?venvId=2', false);

        expect(openDialog).not.toHaveBeenCalled();
        const cards = (fixture.nativeElement as HTMLElement).querySelectorAll('app-venv-card');
        expect(cards[1].contains(document.activeElement)).toBe(true);
    });

    it('drops the param from the URL without cancelling a navigation the user starts while the list loads', async () => {
        let letThrough: (allowed: boolean) => void = () => undefined;
        // held at its guard until the list has loaded: a sidenav click that is still on its way
        const openDialog = configure(true, [
            {
                path: 'slow',
                canActivate: [() => new Promise<boolean>((resolve) => (letThrough = resolve))],
                children: [],
            },
        ]);
        const router = TestBed.inject(Router);
        await router.navigateByUrl('/?venvId=2');
        TestBed.createComponent(VenvsListPageComponent).detectChanges();
        await new Promise((resolve) => setTimeout(resolve));
        expect(router.url).toBe('/');

        const navigation = router.navigateByUrl('/slow');
        await new Promise((resolve) => setTimeout(resolve));
        answerList();
        letThrough(true);

        expect(await navigation).toBe(true);
        expect(router.url).toBe('/slow');
        expect(openDialog).toHaveBeenCalledOnce();
    });

    it('opens nothing for an unknown venv id', async () => {
        const { fixture, openDialog } = await openAt('/?venvId=999', true);

        expect(openDialog).not.toHaveBeenCalled();
        expect((fixture.nativeElement as HTMLElement).contains(document.activeElement)).toBe(false);
    });
});

describe('VenvsListPageComponent custom libraries tab', () => {
    let fixture: ComponentFixture<VenvsListPageComponent>;
    let host: HTMLElement;
    let http: HttpTestingController;

    function library(id: number, name: string): CustomLibrary {
        return {
            id,
            name,
            owner: null,
            status: 'completed',
            error: null,
            created_at: '2026-01-02T03:04:05Z',
            updated_at: '2026-01-02T03:04:05Z',
        };
    }

    function renderedLibraryNames(): string[] {
        return Array.from(host.querySelectorAll('.custom-library-card__name')).map((node) => node.textContent!.trim());
    }

    function render(canReadCustomLibraries: boolean, libraries: CustomLibrary[] = []): void {
        TestBed.configureTestingModule({
            imports: [VenvsListPageComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode) =>
                            resource === ResourceCode.CustomLibraries ? canReadCustomLibraries : true,
                        canAny: () => true,
                    },
                },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });

        fixture = TestBed.createComponent(VenvsListPageComponent);
        host = fixture.nativeElement as HTMLElement;
        http = TestBed.inject(HttpTestingController);
        fixture.detectChanges();

        const pending = http.match((request) => request.url === `${API_URL}venvs/`);
        pending[0].flush({ count: 0, limit: 1000, offset: 0, next: null, previous: null, result: [] });
        fixture.detectChanges();

        // The libraries list is fetched with the page, not with its tab.
        for (const request of http.match((candidate) => candidate.url === `${API_URL}custom-libraries/`)) {
            request.flush({
                count: libraries.length,
                limit: 1000,
                offset: 0,
                next: null,
                previous: null,
                result: libraries,
            });
        }
        fixture.detectChanges();
    }

    function tab(label: string): HTMLElement | undefined {
        return Array.from(host.querySelectorAll<HTMLElement>('.tabs-left app-tab-button')).find((button) =>
            button.textContent!.includes(label)
        );
    }

    beforeEach(() => {
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it('hides the tab from a caller who may not read custom libraries', () => {
        render(false);

        expect(tab('Custom Libraries')).toBeUndefined();
        expect(http.match((request) => request.url === `${API_URL}custom-libraries/`)).toHaveLength(0);
    });

    it('swaps the list, the create button and the venv toolbar when the tab is opened', () => {
        render(true);
        expect(host.querySelector('.filter-trigger')).not.toBeNull();

        tab('Custom Libraries')!.querySelector('button')!.click();
        fixture.detectChanges();

        // Nothing is fetched on the way in: the list was loaded with the page.
        expect(http.match((request) => request.url === `${API_URL}custom-libraries/`)).toHaveLength(0);
        expect(host.querySelector('.custom-libraries__empty')).not.toBeNull();
        // The libraries tab has a search and an order of its own; the venv filter is not part of it.
        expect(host.querySelector('.filter-trigger')).toBeNull();
        expect(host.querySelector('.search')).not.toBeNull();
        expect(host.querySelector('.header-actions')!.textContent).toContain('Create custom library');
    });

    it('narrows and orders the libraries without asking the backend again', () => {
        render(true, [library(1, 'zeta-utils'), library(2, 'alpha-utils'), library(3, 'beta-utils')]);
        tab('Custom Libraries')!.querySelector('button')!.click();
        fixture.detectChanges();

        const search = host.querySelector<HTMLInputElement>('.search__input')!;
        search.value = 'alpha';
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(renderedLibraryNames()).toEqual(['alpha-utils']);
        expect(http.match(() => true)).toHaveLength(0);

        search.value = '';
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        host.querySelector<HTMLElement>('.tabs-right .menu-trigger')!.click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLElement>('.sort-menu .menu-item'))
            .find((item) => item.textContent!.includes('A to Z'))!
            .click();
        fixture.detectChanges();

        expect(renderedLibraryNames()).toEqual(['alpha-utils', 'beta-utils', 'zeta-utils']);
        expect(http.match(() => true)).toHaveLength(0);
    });
});
