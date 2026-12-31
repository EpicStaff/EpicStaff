import { Dialog } from '@angular/cdk/dialog';
import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter, Router, Routes } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { NEVER, of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import {
    ImportWithReviewConfig,
    ImportWithReviewService,
} from '../../../flows/components/import-review-dialog/import-with-review.service';
import { VenvCardComponent } from '../../components/venv-card/venv-card.component';
import { VenvDialogComponent } from '../../components/venv-dialog/venv-dialog.component';
import { CustomLibrary } from '../../models/custom-library.model';
import { Venv, VenvStatus } from '../../models/venv.model';
import { CustomLibrariesListPageComponent } from '../custom-libraries-list-page/custom-libraries-list-page.component';
import { VenvsListPageComponent } from './venvs-list-page.component';

const API_URL = 'http://api/';
const SEARCH_DEBOUNCE_MS = 300;
const POLL_INTERVAL_MS = 2_000;

function venv(id: number, name: string, status: VenvStatus = 'completed'): Venv {
    return {
        id,
        name,
        libs: [],
        status,
        error: null,
        owner: null,
        created_at: null,
        is_favorite: false,
        is_default: false,
    };
}

function customLibrary(id: number, name: string): CustomLibrary {
    return {
        id,
        name,
        owner: null,
        status: 'completed',
        error: null,
        created_at: '2026-01-02T03:04:05Z',
        updated_at: '2026-01-02T03:04:05Z',
        is_favorite: false,
    };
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
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn(), info: vi.fn() } },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: () => 30 } },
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

    function requestDelete(name: string): void {
        answerList([venv(1, name)]);
        const card = fixture.debugElement.query(By.directive(VenvCardComponent));
        card.componentInstance.deleteRequested.emit();
    }

    it('says a deleted venv moves to the recycle bin, and sends nothing when I cancel', () => {
        const confirm = vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(false));

        requestDelete('alpha');

        expect(confirm).toHaveBeenCalledOnce();
        expect(confirm.mock.calls[0][0].message).toContain('recycle bin');
        expect(http.match((request) => request.method === 'DELETE')).toHaveLength(0);
    });

    it('says the venv moved to the recycle bin once the delete succeeds', () => {
        vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(true));

        requestDelete('alpha');
        http.expectOne({ method: 'DELETE', url: `${API_URL}venvs/1/` }).flush(null, {
            status: 204,
            statusText: 'No Content',
        });

        const success = TestBed.inject(ToastService).success as ReturnType<typeof vi.fn>;
        expect(success).toHaveBeenCalledOnce();
        expect(success.mock.calls[0][0]).toContain('recycle bin');
    });

    function requestDefault(target: Venv, isDefault: boolean): void {
        answerList([target]);
        const card = fixture.debugElement.query(By.directive(VenvCardComponent));
        card.componentInstance.defaultChange.emit(isDefault);
    }

    it.each([
        { method: 'POST', isDefault: true },
        { method: 'DELETE', isDefault: false },
    ])(
        'sends $method for is_default $isDefault, names the venv in the toast, then reloads',
        ({ method, isDefault }) => {
            requestDefault({ ...venv(1, 'Common'), is_default: !isDefault }, isDefault);

            http.expectOne({ method, url: `${API_URL}venvs/1/default/` }).flush(null);

            const success = TestBed.inject(ToastService).success as ReturnType<typeof vi.fn>;
            expect(success).toHaveBeenCalledOnce();
            expect(success.mock.calls[0][0]).toContain('Common');
            expect(listRequests()).toHaveLength(1);
        }
    );

    it("shows the server's reason when the venv cannot become the default", () => {
        requestDefault({ ...venv(1, 'Common', 'failed') }, true);

        http.expectOne({ method: 'POST', url: `${API_URL}venvs/1/default/` }).flush(
            {
                type: 'client_error',
                errors: [{ code: 'venv_build_failed', detail: 'Build failed, no default.', attr: null, context: null }],
            },
            { status: 409, statusText: 'Conflict' }
        );

        const error = TestBed.inject(ToastService).error as ReturnType<typeof vi.fn>;
        expect(error.mock.calls[0][0]).toContain('Build failed, no default.');
    });

    it.each([
        { isDefault: true, warns: true },
        { isDefault: false, warns: false },
    ])('warns about losing the default before deleting: $warns for is_default $isDefault', ({ isDefault, warns }) => {
        const confirm = vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(false));

        answerList([{ ...venv(1, 'Common'), is_default: isDefault }]);
        fixture.debugElement.query(By.directive(VenvCardComponent)).componentInstance.deleteRequested.emit();

        expect(confirm.mock.calls[0][0].caution !== undefined).toBe(warns);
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

        expect(host.querySelector('.venv-card__icon-btn--accent[aria-label="Remove from favorites"]')).not.toBeNull();
        const request = http.expectOne({ method: 'POST', url: `${API_URL}venvs/1/favorite/` });
        request.flush(null, { status: 500, statusText: 'Server Error' });
        fixture.detectChanges();

        expect(host.querySelector('.venv-card__icon-btn[aria-label="Add to favorites"]')).not.toBeNull();
        expect(host.querySelector('.venv-card__icon-btn--accent[aria-label$="favorites"]')).toBeNull();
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

    it('keeps polling a venv that waits for a custom library, and tells me once it is ready', () => {
        answerList([venv(1, 'alpha', 'waiting')]);
        expect(renderedNames()).toEqual(['alpha']);

        vi.advanceTimersByTime(POLL_INTERVAL_MS);
        answerList([venv(1, 'alpha', 'completed')]);

        expect(TestBed.inject(ToastService).success).toHaveBeenCalledOnce();
    });

    function click(selector: string): void {
        host.querySelector<HTMLElement>(selector)!.click();
        fixture.detectChanges();
    }

    /** Ticks the checkbox of the venv card at `index`. */
    function tick(index: number): void {
        host.querySelectorAll<HTMLInputElement>('[data-test="venv-card-select"] input').item(index).click();
        fixture.detectChanges();
    }

    /** Opens a Bulk Actions or ⋮ menu inside `menuSelector`; its items render in the overlay, outside the host. */
    function openMenu(menuSelector: string): HTMLElement[] {
        host.querySelector<HTMLElement>(`${menuSelector} [data-test="actions-menu-trigger"]`)!.click();
        fixture.detectChanges();
        return Array.from(document.querySelectorAll<HTMLElement>('.actions-menu__item'));
    }

    /** Picks the venv card at `index` through Select in its ⋮ menu, which also starts the picking. */
    function selectFromMenu(index: number): void {
        host.querySelectorAll<HTMLElement>('[data-test="venv-card-menu"] [data-test="actions-menu-trigger"]')
            .item(index)
            .click();
        fixture.detectChanges();
        document.querySelector<HTMLElement>('[data-test="actions-menu-select"]')!.click();
        fixture.detectChanges();
    }

    function bulk(action: string): void {
        openMenu('[data-test="venvs-bulk-actions"]')
            .find((item) => item.dataset['test'] === `actions-menu-${action}`)!
            .click();
        fixture.detectChanges();
    }

    it('updates only the venvs I pick, then reloads the list', () => {
        vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(true));
        answerList([
            venvWithUpdate(1, 'alpha', 'pandas'),
            venvWithUpdate(2, 'beta', 'numpy'),
            venvWithUpdate(3, 'gamma', 'six'),
        ]);

        selectFromMenu(0);
        tick(2);
        bulk('update-libraries');

        http.expectOne(`${API_URL}venvs/1/`).flush(venv(1, 'alpha', 'declared'));
        http.expectOne(`${API_URL}venvs/3/`).flush(venv(3, 'gamma', 'declared'));
        http.expectNone(`${API_URL}venvs/2/`);
        fixture.detectChanges();
        answerList([venv(1, 'alpha', 'declared'), venvWithUpdate(2, 'beta', 'numpy'), venv(3, 'gamma', 'declared')]);
        expect(host.querySelectorAll('.venv-card--selected')).toHaveLength(0);
    });

    function updatableVenv(): Venv {
        return {
            ...venv(1, 'alpha'),
            libs: [
                {
                    name: 'pandas',
                    specification: '>=2.0',
                    version: '2.1.0',
                    available_version: '2.2.0',
                    description: null,
                    is_custom: false,
                },
                { name: 'numpy', specification: '>=1.0', version: '2.0.0', description: null, is_custom: false },
            ],
        };
    }

    function updateFromCard(): void {
        click('[data-test="venv-card-updates-button"]');
    }

    it('rebuilds the venv with its updates at the found versions once I confirm, then reloads the list', () => {
        vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(true));
        answerList([updatableVenv()]);

        updateFromCard();

        const request = http.expectOne(`${API_URL}venvs/1/`);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({
            libs: [
                { name: 'pandas', specification: '>=2.0', version: '2.2.0', description: null, is_custom: false },
                { name: 'numpy', specification: '>=1.0', version: '2.0.0', description: null, is_custom: false },
            ],
        });
        request.flush({ ...updatableVenv(), status: 'declared' });
        answerList([{ ...updatableVenv(), status: 'declared' }]);
    });

    it('lists several libraries of one venv in a collapsed breakdown, not in the message', () => {
        const confirm = vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(false));
        const libs = Array.from({ length: 20 }, (_, index) => ({
            name: `library-${index}`,
            specification: '>=1.0',
            version: '1.0.0',
            available_version: `1.${index + 1}.0`,
            description: null,
            is_custom: false,
        }));
        answerList([{ ...venv(1, 'alpha'), libs }]);

        updateFromCard();

        const [options] = confirm.mock.calls[0];
        expect(options.message).toContain('Update 20 libraries in <strong>alpha</strong>?');
        expect(options.message).not.toContain('library-0');
        expect(options.breakdown?.items).toHaveLength(20);
        expect(options.breakdown?.items[0]).toEqual({ label: 'library-0', count: 1, value: '1.0.0 → 1.1.0' });
    });

    it('names a single library in the message, with no breakdown', () => {
        const confirm = vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(false));
        answerList([updatableVenv()]);

        updateFromCard();

        const [options] = confirm.mock.calls[0];
        expect(options.message).toContain('Update <strong>pandas</strong> to 2.2.0 in <strong>alpha</strong>?');
        expect(options.breakdown).toBeUndefined();
    });

    it('sends nothing when I decline the update', () => {
        vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(false));
        answerList([updatableVenv()]);

        updateFromCard();

        http.expectNone(`${API_URL}venvs/1/`);
    });

    function venvWithUpdate(id: number, name: string, lib: string): Venv {
        return {
            ...venv(id, name),
            libs: [
                {
                    name: lib,
                    specification: '>=1.0',
                    version: '1.0.0',
                    available_version: '1.2.0',
                    description: null,
                    is_custom: false,
                },
            ],
        };
    }

    function updateSelected(): void {
        bulk('select-all');
        bulk('update-libraries');
    }

    it('updates every picked venv that has updates, one rebuild each, and skips the others', () => {
        const toast = TestBed.inject(ToastService);
        vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(true));
        answerList([venvWithUpdate(1, 'alpha', 'pandas'), venvWithUpdate(2, 'beta', 'numpy'), venv(3, 'gamma')]);

        updateSelected();

        const first = http.expectOne(`${API_URL}venvs/1/`);
        const second = http.expectOne(`${API_URL}venvs/2/`);
        http.expectNone(`${API_URL}venvs/3/`);
        expect(first.request.body).toEqual({
            libs: [{ name: 'pandas', specification: '>=1.0', version: '1.2.0', description: null, is_custom: false }],
        });
        expect(second.request.body).toEqual({
            libs: [{ name: 'numpy', specification: '>=1.0', version: '1.2.0', description: null, is_custom: false }],
        });
        first.flush(venv(1, 'alpha', 'declared'));
        second.flush(venv(2, 'beta', 'declared'));
        fixture.detectChanges();
        expect(toast.success).toHaveBeenCalledWith('2 virtual environments are being rebuilt');
        answerList([venv(1, 'alpha', 'declared'), venv(2, 'beta', 'declared'), venv(3, 'gamma')]);
    });

    it('lists each picked venv and its number of updates in the breakdown', () => {
        const confirm = vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(false));
        answerList([venvWithUpdate(1, 'alpha', 'pandas'), venvWithUpdate(2, 'beta', 'numpy')]);

        updateSelected();

        const [options] = confirm.mock.calls[0];
        expect(options.breakdown?.items).toEqual([
            { label: 'alpha', count: 1 },
            { label: 'beta', count: 1 },
        ]);
    });

    it('updates the other venvs when one refuses the change', () => {
        const toast = TestBed.inject(ToastService);
        vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirm').mockReturnValue(of(true));
        answerList([venvWithUpdate(1, 'alpha', 'pandas'), venvWithUpdate(2, 'beta', 'numpy')]);

        updateSelected();

        http.expectOne(`${API_URL}venvs/1/`).flush({ detail: 'locked' }, { status: 400, statusText: 'Bad Request' });
        http.expectOne(`${API_URL}venvs/2/`).flush(venv(2, 'beta', 'declared'));
        fixture.detectChanges();
        expect(toast.success).toHaveBeenCalledWith('1 virtual environment is being rebuilt');
        expect(toast.error).toHaveBeenCalledWith('1 virtual environment could not be updated');
        answerList([venv(1, 'alpha'), venv(2, 'beta', 'declared')]);
    });

    it('says so and sends nothing when no picked venv has updates', () => {
        answerList([venv(1, 'alpha')]);

        updateSelected();

        expect(TestBed.inject(ToastService).info).toHaveBeenCalledWith(
            'None of the selected virtual environments has library updates.'
        );
        expect(http.match((request) => request.method === 'PATCH')).toHaveLength(0);
    });

    it('offers only Select all in Bulk Actions until a venv is picked', () => {
        answerList([venvWithUpdate(1, 'alpha', 'pandas')]);

        expect(openMenu('[data-test="venvs-bulk-actions"]').map((item) => item.textContent!.trim())).toEqual([
            'Select all',
        ]);
    });

    it('shows the checkboxes only once I pick a venv, and hides them when I deselect all', () => {
        answerList([venv(1, 'alpha'), venv(2, 'beta')]);
        expect(host.querySelector('[data-test="venv-card-select"]')).toBeNull();

        selectFromMenu(1);
        expect(host.querySelectorAll('[data-test="venv-card-select"]')).toHaveLength(2);
        expect(host.querySelectorAll('.venv-card--selected')).toHaveLength(1);

        bulk('select-all');
        bulk('deselect-all');
        expect(host.querySelector('[data-test="venv-card-select"]')).toBeNull();
    });

    it('offers the actions on what I picked once a venv is picked', () => {
        answerList([venvWithUpdate(1, 'alpha', 'pandas'), venv(2, 'beta')]);

        selectFromMenu(0);

        expect(openMenu('[data-test="venvs-bulk-actions"]').map((item) => item.textContent!.trim())).toEqual([
            'Select all',
            'Deselect all',
            'Update libraries (1)',
            'Export selected',
        ]);
    });

    it('exports one venv from its card menu', () => {
        answerList([venv(1, 'alpha'), venv(2, 'beta')]);

        const cardMenus = host.querySelectorAll<HTMLElement>(
            '[data-test="venv-card-menu"] [data-test="actions-menu-trigger"]'
        );
        cardMenus.item(1).click();
        fixture.detectChanges();
        document.querySelector<HTMLElement>('[data-test="actions-menu-export"]')!.click();
        fixture.detectChanges();

        const start = http.expectOne({ method: 'POST', url: `${API_URL}venvs/export-jobs/` });
        expect(start.request.body).toEqual({ ids: [2] });
    });

    it('exports the venvs I pick after Export as one job, then leaves the picking', () => {
        answerList([venv(1, 'alpha'), venv(2, 'beta'), venv(3, 'gamma')]);

        click('[data-test="venvs-export-button"]');
        tick(0);
        tick(2);
        expect(host.querySelector('[data-test="venvs-export-selected-button"]')!.textContent).toContain(
            'Export 2 virtual environments'
        );
        click('[data-test="venvs-export-selected-button"]');

        const start = http.expectOne({ method: 'POST', url: `${API_URL}venvs/export-jobs/` });
        expect(start.request.body).toEqual({ ids: [1, 3] });
        expect(host.querySelectorAll('.venv-card--selected')).toHaveLength(0);
        expect(host.querySelector('[data-test="venvs-export-button"]')).not.toBeNull();
    });

    it.each([
        { picked: 0, label: 'Export 0 virtual environments' },
        { picked: 1, label: 'Export 1 virtual environment' },
    ])('counts $picked picked venv(s) on the export button as $label', ({ picked, label }) => {
        answerList([venv(1, 'alpha'), venv(2, 'beta')]);

        click('[data-test="venvs-export-button"]');
        for (let index = 0; index < picked; index++) tick(index);

        expect(host.querySelector('[data-test="venvs-export-selected-button"]')!.textContent!.trim()).toBe(label);
    });

    function openCustomLibrariesExport(): void {
        answerList([]);
        fixture.componentInstance.selectTab('custom-libraries');
        fixture.detectChanges();
        fixture.debugElement.query(By.directive(CustomLibrariesListPageComponent)).componentInstance.reload();
        http.expectOne((request) => request.url === `${API_URL}custom-libraries/`).flush({
            count: 2,
            limit: 1000,
            offset: 0,
            next: null,
            previous: null,
            result: [customLibrary(1, 'acme-utils'), customLibrary(2, 'acme-ml')],
        });
        fixture.detectChanges();
        click('[data-test="custom-libraries-export-button"]');
    }

    function tickLibrary(index: number): void {
        host.querySelectorAll<HTMLInputElement>('[data-test="custom-library-card-select"] input').item(index).click();
        fixture.detectChanges();
    }

    it.each([
        { picked: 0, label: 'Export 0 custom libraries' },
        { picked: 2, label: 'Export 2 custom libraries' },
    ])('counts $picked picked custom libraries on the export button as $label', ({ picked, label }) => {
        openCustomLibrariesExport();
        for (let index = 0; index < picked; index++) tickLibrary(index);

        expect(host.querySelector('[data-test="custom-libraries-export-selected-button"]')!.textContent!.trim()).toBe(
            label
        );
    });

    it('exports the custom libraries I pick from the header of their tab', () => {
        openCustomLibrariesExport();
        tickLibrary(1);
        expect(host.querySelector('[data-test="custom-libraries-export-selected-button"]')!.textContent!.trim()).toBe(
            'Export 1 custom library'
        );
        click('[data-test="custom-libraries-export-selected-button"]');

        const start = http.expectOne({ method: 'POST', url: `${API_URL}custom-libraries/export-jobs/` });
        expect(start.request.body).toEqual({ ids: [2] });
        expect(host.querySelector('[data-test="custom-libraries-export-button"]')).not.toBeNull();
    });

    it('sends nothing when I cancel the export picking', () => {
        answerList([venv(1, 'alpha')]);

        click('[data-test="venvs-export-button"]');
        tick(0);
        click('[data-test="venvs-export-cancel-button"]');

        expect(http.match((request) => request.url.includes('export-jobs'))).toHaveLength(0);
        expect(host.querySelectorAll('.venv-card--selected')).toHaveLength(0);
    });

    it('imports a venv archive from the header, then reloads the venvs and the custom libraries it may carry', () => {
        answerList([]);
        let config: ImportWithReviewConfig | undefined;
        vi.spyOn(TestBed.inject(ImportWithReviewService), 'pickAndImport').mockImplementation((given) => {
            config = given;
            return of({});
        });

        click('[data-test="venvs-import-button"]');

        expect(config?.accept).toBe('.zip');
        config!.importFile(new File(['zip'], 'venv.zip')).subscribe();
        http.expectOne({ method: 'POST', url: `${API_URL}venvs/import/` });
        expect(listRequests()).toHaveLength(1);
        expect(http.match((request) => request.url === `${API_URL}custom-libraries/`)).toHaveLength(1);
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
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn(), info: vi.fn() } },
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

    function configure(
        can: (resource: ResourceCode, action?: ActionCode) => boolean,
        routes: Routes = []
    ): ReturnType<typeof vi.fn> {
        const openDialog = vi.fn(() => ({ closed: NEVER }));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter(routes),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: PermissionsService, useValue: { can, canAny: can } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn(), info: vi.fn() } },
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

    it('offers neither Import nor Export to a caller who may only read venvs', () => {
        configure((resource, action) => resource === ResourceCode.Venvs && action === ActionCode.Read);
        const fixture = TestBed.createComponent(VenvsListPageComponent);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url === `${API_URL}venvs/`)
            .flush(page([venv(1, 'alpha')]));
        fixture.detectChanges();

        const host = fixture.nativeElement as HTMLElement;
        expect(host.querySelector('.venv-card__name')).not.toBeNull();
        expect(host.querySelector('[data-test="venvs-import-button"]')).toBeNull();
        expect(host.querySelector('[data-test="venvs-export-button"]')).toBeNull();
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
