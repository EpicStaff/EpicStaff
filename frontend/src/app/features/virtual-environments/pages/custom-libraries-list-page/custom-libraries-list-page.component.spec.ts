import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode } from '@shared/models';
import { Observable, of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import {
    ImportWithReviewConfig,
    ImportWithReviewService,
} from '../../../flows/components/import-review-dialog/import-with-review.service';
import { CustomLibrary } from '../../models/custom-library.model';
import { CustomLibrariesListPageComponent } from './custom-libraries-list-page.component';

const API_URL = 'http://api/';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function library(id: number, name: string | null): CustomLibrary {
    return {
        id,
        name,
        owner: { id: 1, email: 'dana@example.com', display_name: 'Dana' },
        status: 'completed',
        error: null,
        created_at: '2026-01-02T03:04:05Z',
        updated_at: '2026-01-02T03:04:05Z',
        is_favorite: false,
    };
}

describe('CustomLibrariesListPageComponent', () => {
    let fixture: ComponentFixture<CustomLibrariesListPageComponent>;
    let host: HTMLElement;
    let http: HttpTestingController;
    let confirmation: Subject<boolean>;
    let dialogClosed: Subject<unknown>;

    function answerList(libraries: CustomLibrary[]): void {
        const pending = http.match((request) => request.url === `${API_URL}custom-libraries/`);
        expect(pending).toHaveLength(1);
        pending[0].flush({
            count: libraries.length,
            limit: 1000,
            offset: 0,
            next: null,
            previous: null,
            result: libraries,
        });
        fixture.detectChanges();
    }

    function renderedNames(): string[] {
        return Array.from(host.querySelectorAll('.custom-library-card__name')).map((node) => node.textContent!.trim());
    }

    /** Opens the ⋮ menu of the card at `index` and gives its Delete item, which renders in the overlay. */
    function deleteButton(index = 0): HTMLElement {
        host.querySelectorAll<HTMLElement>('[data-test="custom-library-card-menu"] [data-test="actions-menu-trigger"]')
            .item(index)
            .click();
        fixture.detectChanges();
        return document.querySelector<HTMLElement>('[data-test="actions-menu-delete"]')!;
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        confirmation = new Subject<boolean>();
        dialogClosed = new Subject<unknown>();

        TestBed.configureTestingModule({
            imports: [CustomLibrariesListPageComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                {
                    provide: ConfirmationDialogService,
                    useValue: { confirmDelete: (): Observable<boolean> => confirmation },
                },
                { provide: Dialog, useValue: { open: () => ({ closed: dialogClosed }) } },
            ],
        });

        fixture = TestBed.createComponent(CustomLibrariesListPageComponent);
        host = fixture.nativeElement as HTMLElement;
        http = TestBed.inject(HttpTestingController);
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('deletes only after the confirmation is answered, then reloads the list', () => {
        answerList([library(1, 'acme-utils')]);

        deleteButton().click();
        fixture.detectChanges();
        expect(http.match(() => true)).toHaveLength(0);

        confirmation.next(true);
        confirmation.complete();
        fixture.detectChanges();
        http.expectOne({ method: 'DELETE', url: `${API_URL}custom-libraries/1/` }).flush(null, {
            status: 204,
            statusText: 'No Content',
        });
        fixture.detectChanges();

        answerList([]);
        expect(renderedNames()).toEqual([]);
    });

    it('ignores a second delete while the first is still waiting on its confirmation', () => {
        answerList([library(1, 'acme-utils'), library(2, 'acme-ml')]);

        deleteButton(0).click();
        deleteButton(1).click();
        fixture.detectChanges();

        confirmation.next(true);
        confirmation.complete();
        fixture.detectChanges();

        const deletes = http.match((request) => request.method === 'DELETE');
        expect(deletes).toHaveLength(1);
        expect(deletes[0].request.url).toBe(`${API_URL}custom-libraries/1/`);
        deletes[0].flush(null, { status: 204, statusText: 'No Content' });
        answerList([library(2, 'acme-ml')]);
    });

    it('shows only the libraries whose name holds the search term', () => {
        answerList([library(1, 'acme-utils'), library(2, 'print-hello-world'), library(3, null)]);

        fixture.componentRef.setInput('searchTerm', 'HELLO');
        fixture.detectChanges();

        // Case is not part of a name, and a library no build has named yet matches nothing.
        expect(renderedNames()).toEqual(['print-hello-world']);
    });

    it.each([
        // The backend's order is left alone by default.
        ['default', ['print-hello-world', 'Naming pending…', 'acme-utils']],
        ['name_asc', ['acme-utils', 'print-hello-world', 'Naming pending…']],
        ['name_desc', ['print-hello-world', 'acme-utils', 'Naming pending…']],
    ])('orders the list by %s', (order, expected) => {
        answerList([library(2, 'print-hello-world'), library(3, null), library(1, 'acme-utils')]);

        fixture.componentRef.setInput('sortOrder', order);
        fixture.detectChanges();

        // Under a name order, a library with no name sorts last: there is nothing to order it by.
        expect(renderedNames()).toEqual(expected);
    });

    it('exports the libraries picked from their menus as one job, then clears the picks', () => {
        answerList([library(1, 'acme-utils'), library(2, 'acme-ml')]);

        expect(host.querySelector('[data-test="custom-library-card-select"]')).toBeNull();
        host.querySelectorAll<HTMLElement>('[data-test="custom-library-card-menu"] [data-test="actions-menu-trigger"]')
            .item(1)
            .click();
        fixture.detectChanges();
        document.querySelector<HTMLElement>('[data-test="actions-menu-select"]')!.click();
        fixture.detectChanges();
        expect(host.querySelectorAll('[data-test="custom-library-card-select"]')).toHaveLength(2);
        fixture.componentInstance.onBulkAction('export-selected');
        fixture.detectChanges();

        const start = http.expectOne({ method: 'POST', url: `${API_URL}custom-libraries/export-jobs/` });
        expect(start.request.body).toEqual({ ids: [2] });
        expect(host.querySelectorAll('.custom-library-card--selected')).toHaveLength(0);
    });

    it('exports one library from its card menu', () => {
        answerList([library(1, 'acme-utils'), library(2, 'acme-ml')]);

        host.querySelectorAll<HTMLElement>('[data-test="custom-library-card-menu"] [data-test="actions-menu-trigger"]')
            .item(0)
            .click();
        fixture.detectChanges();
        document.querySelector<HTMLElement>('[data-test="actions-menu-export"]')!.click();
        fixture.detectChanges();

        const start = http.expectOne({ method: 'POST', url: `${API_URL}custom-libraries/export-jobs/` });
        expect(start.request.body).toEqual({ ids: [1] });
    });

    it('fills the star before the request is answered, and empties it again when the request fails', () => {
        answerList([library(1, 'acme-utils')]);
        const star = (): HTMLElement => host.querySelector<HTMLElement>('[data-test="custom-library-card-favorite"]')!;

        star().click();
        fixture.detectChanges();
        expect(star().getAttribute('aria-pressed')).toBe('true');

        http.expectOne({ method: 'POST', url: `${API_URL}custom-libraries/1/favorite/` }).flush(
            { detail: 'gone' },
            { status: 404, statusText: 'Not Found' }
        );
        fixture.detectChanges();
        expect(star().getAttribute('aria-pressed')).toBe('false');
    });

    it('offers no Bulk Actions and no checkboxes to someone who may not export', () => {
        TestBed.inject(PermissionsService).can = (_resource: unknown, action: unknown) => action !== ActionCode.Export;
        answerList([library(1, 'acme-utils')]);

        expect(fixture.componentInstance.bulkActions()).toEqual([]);
        expect(host.querySelector('[data-test="custom-library-card-select"]')).toBeNull();
    });

    it('exports only the picked libraries the search still shows', () => {
        answerList([library(1, 'acme-utils'), library(2, 'acme-ml')]);
        fixture.componentInstance.toggleSelectAll();
        fixture.componentRef.setInput('searchTerm', 'utils');
        fixture.detectChanges();

        fixture.componentInstance.exportSelected();

        const start = http.expectOne({ method: 'POST', url: `${API_URL}custom-libraries/export-jobs/` });
        expect(start.request.body).toEqual({ ids: [1] });
    });

    it('imports a custom library archive, then reloads the list', () => {
        answerList([]);
        let config: ImportWithReviewConfig | undefined;
        vi.spyOn(TestBed.inject(ImportWithReviewService), 'pickAndImport').mockImplementation((given) => {
            config = given;
            return of({});
        });

        fixture.componentInstance.openImportDialog();

        expect(config?.accept).toBe('.zip');
        config!.importFile(new File(['zip'], 'custom_library.zip')).subscribe();
        http.expectOne({ method: 'POST', url: `${API_URL}custom-libraries/import/` });
        answerList([library(1, 'acme-utils')]);
        expect(renderedNames()).toEqual(['acme-utils']);
    });
});
