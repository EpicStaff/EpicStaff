import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { HttpErrorResponse } from '@angular/common/http';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode } from '@shared/models';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { KeyValueTable, KeyValueTableUsage } from '../../models/key-value-table.model';
import { KeyValueTablesApiService } from '../../services/key-value-tables-api.service';
import { KeyValueTablesPageComponent } from './key-value-tables-page.component';

function table(id: number, name: string): KeyValueTable {
    return {
        id,
        name,
        description: '',
        entry_count: 0,
        created_at: '',
        updated_at: '',
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    };
}

const TABLES: KeyValueTable[] = [table(1, 'profiles'), table(2, 'orders')];

// jsdom has no ResizeObserver; app-button's overflow directive and AG Grid only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface PageOptions {
    allowed?: (action: ActionCode) => boolean;
    usage?: Observable<KeyValueTableUsage>;
    confirmed?: boolean;
    created?: KeyValueTable | null;
    tables?: KeyValueTable[];
}

function setUpPage(options: PageOptions = {}) {
    // The server's list: a create adds to it and a delete removes from it, so only a reload shows the change.
    let serverTables = options.tables ?? TABLES;
    const api = {
        getTables: vi.fn(() => of(serverTables)),
        getEntries: () => of({ count: 0, next: null, previous: null, results: [] }),
        getUsage: vi.fn<KeyValueTablesApiService['getUsage']>(
            () => options.usage ?? of({ node_count: 0, flow_count: 0 })
        ),
        deleteTable: vi.fn((id: number) => {
            serverTables = serverTables.filter((serverTable) => serverTable.id !== id);
            return of(undefined);
        }),
    };
    const confirmed = options.confirmed ?? true;
    const confirmation = {
        confirm: vi.fn<ConfirmationDialogService['confirm']>(() => of(confirmed)),
        confirmMoveToRecycleBin: vi.fn<ConfirmationDialogService['confirmMoveToRecycleBin']>(() => of(confirmed)),
    };
    // Stands in for the create dialog, which saves the table itself and closes with it.
    const dialogOpen = vi.fn<(component: unknown, config?: unknown) => { closed: Observable<KeyValueTable> }>(() => {
        const created = options.created;
        if (!created) return { closed: NEVER };
        serverTables = [...serverTables, created];
        return { closed: of(created) };
    });
    const allowed = options.allowed ?? (() => true);
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            { provide: PermissionsService, useValue: { can: (_: string, action: ActionCode) => allowed(action) } },
            { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
            { provide: KeyValueTablesApiService, useValue: api },
            { provide: ConfirmationDialogService, useValue: confirmation },
            { provide: Dialog, useValue: { open: dialogOpen } },
        ],
    });
    return { api, confirmation };
}

function createPage(): ComponentFixture<KeyValueTablesPageComponent> {
    const fixture = TestBed.createComponent(KeyValueTablesPageComponent);
    // The first pass loads the tables and selects one; the second renders the selected table's grid.
    fixture.detectChanges();
    fixture.detectChanges();
    return fixture;
}

function listedTables(fixture: ComponentFixture<KeyValueTablesPageComponent>): string[] {
    return [...(fixture.nativeElement as HTMLElement).querySelectorAll('.table-list__name')].map(
        (name) => name.textContent?.trim() ?? ''
    );
}

function shownTable(fixture: ComponentFixture<KeyValueTablesPageComponent>): string | undefined {
    return (fixture.nativeElement as HTMLElement).querySelector('.entries-grid__title')?.textContent?.trim();
}

// Opens the row's ⋮ menu in the sidebar and chooses Delete, as a user does.
function requestDelete(fixture: ComponentFixture<KeyValueTablesPageComponent>, rowIndex: number): void {
    const triggers = (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
        '.table-list__hover-btn'
    );
    triggers[rowIndex].click();
    fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    const items = [...overlay.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')];
    items.find((item) => item.textContent?.trim() === 'Delete')?.click();
    fixture.detectChanges();
}

describe('KeyValueTablesPageComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    describe('create table', () => {
        function addButton(fixture: ComponentFixture<KeyValueTablesPageComponent>): HTMLElement | null {
            return (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('.table-list__header app-button');
        }

        it('reloads the list after the create dialog saves a table, and shows the new table', () => {
            setUpPage({ tables: [TABLES[0]], created: table(3, 'invoices') });
            const fixture = createPage();
            expect(shownTable(fixture)).toBe('profiles');

            addButton(fixture)?.click();
            fixture.detectChanges();
            fixture.detectChanges();

            expect(listedTables(fixture)).toEqual(['profiles', 'invoices']);
            expect(shownTable(fixture)).toBe('invoices');
        });

        it('hides the Add button without create permission', () => {
            setUpPage({ allowed: (action) => action !== ActionCode.Create });
            expect(addButton(createPage())).toBeNull();
        });
    });

    describe('delete table', () => {
        it('deletes a used table on confirm and drops it from the list', () => {
            const { api, confirmation } = setUpPage({ usage: of({ node_count: 1, flow_count: 1 }) });
            const fixture = createPage();

            requestDelete(fixture, 0);

            expect(api.getUsage).toHaveBeenCalledWith(1);
            expect(confirmation.confirm).toHaveBeenCalledOnce();
            expect(api.deleteTable).toHaveBeenCalledExactlyOnceWith(1);
            fixture.detectChanges();
            expect(listedTables(fixture)).toEqual(['orders']);
            expect(shownTable(fixture)).toBe('orders');
        });

        it('asks only to move an unused table to the recycle bin', () => {
            const { api, confirmation } = setUpPage({ usage: of({ node_count: 0, flow_count: 0 }) });
            requestDelete(createPage(), 0);

            expect(confirmation.confirmMoveToRecycleBin).toHaveBeenCalledWith('profiles', 7);
            expect(confirmation.confirm).not.toHaveBeenCalled();
            expect(api.deleteTable).toHaveBeenCalledWith(1);
        });

        it('still lets the table be deleted after confirming when the usage cannot be fetched', () => {
            const { api, confirmation } = setUpPage({
                usage: throwError(() => new HttpErrorResponse({ status: 500 })),
            });
            requestDelete(createPage(), 0);

            expect(confirmation.confirm).toHaveBeenCalledOnce();
            expect(api.deleteTable).toHaveBeenCalledWith(1);
        });

        it('does not delete when the confirmation is cancelled', () => {
            const { api, confirmation } = setUpPage({ usage: of({ node_count: 2, flow_count: 1 }), confirmed: false });
            requestDelete(createPage(), 0);

            expect(confirmation.confirm).toHaveBeenCalledOnce();
            expect(api.deleteTable).not.toHaveBeenCalled();
        });

        it('asks for usage, opens the confirmation and deletes once when the delete is requested repeatedly', () => {
            const usage = new Subject<KeyValueTableUsage>();
            const { api, confirmation } = setUpPage({ usage });
            const fixture = createPage();

            requestDelete(fixture, 0);
            requestDelete(fixture, 0);
            requestDelete(fixture, 1);
            expect(api.getUsage).toHaveBeenCalledOnce();

            usage.next({ node_count: 1, flow_count: 1 });
            usage.complete();
            fixture.detectChanges();

            expect(confirmation.confirm).toHaveBeenCalledOnce();
            expect(api.deleteTable).toHaveBeenCalledExactlyOnceWith(1);
        });

        it('allows another delete once a cancelled one has ended', () => {
            const { api } = setUpPage({ confirmed: false });
            const fixture = createPage();
            requestDelete(fixture, 0);

            requestDelete(fixture, 1);

            expect(api.getUsage).toHaveBeenCalledTimes(2);
            expect(api.getUsage).toHaveBeenLastCalledWith(2);
        });
    });
});
