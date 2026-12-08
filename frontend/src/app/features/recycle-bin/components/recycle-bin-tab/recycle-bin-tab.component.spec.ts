import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import {
    ConfirmationDialogData,
    ConfirmationDialogService,
    ConfirmationResult,
    SearchComponent,
} from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable, of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { GetRecycleBinDetailResponse, RecycleBinTabKey } from '../../models/recycle-bin.model';
import { RecycleBinTableComponent } from '../recycle-bin-table/recycle-bin-table.component';
import { RecycleBinTabComponent } from './recycle-bin-tab.component';

const API_URL = 'http://api/';
const FLOWS_BIN = `${API_URL}graphs/recycle-bin/`;

/** The first page of a bin, newest first, plus any other query parameters in the order they are sent. */
function listUrl(bin: string, query = ''): string {
    return `${bin}?limit=50&offset=0&ordering=-deleted_at${query}`;
}

const FLOWS_LIST = listUrl(FLOWS_BIN);
const FILES_LIST = listUrl(`${API_URL}storage/recycle-bin/`);
const PYTHON_TOOLS_BIN = `${API_URL}python-code-tool/recycle-bin/`;
const MCP_TOOLS_BIN = `${API_URL}mcp-tools/recycle-bin/`;

const ROW_RESTORE = '.table-row app-activate-button button';
const ROW_DELETE = '.table-row app-delete-button button';
const RESTORE_SELECTED = '.bin-toolbar__restore-selected button';
const DELETE_SELECTED = '.bin-toolbar__delete-selected button';

function entry(
    id: number,
    name: string,
    overrides: { deleted_at?: string; days_left?: number; details?: GetRecycleBinDetailResponse[] } = {}
) {
    return {
        id,
        name,
        deleted_at: '2026-10-01T10:00:00Z',
        days_left: 5,
        details: [] as GetRecycleBinDetailResponse[],
        contents: [] as { name: string; kind: string }[],
        hidden_contents: [] as { kind: string; count: number }[],
        contents_total: 0,
        ...overrides,
    };
}

function storageEntry(id: number, path: string) {
    return { ...entry(id, path), item_type: path.endsWith('/') ? 'folder' : 'file' };
}

function page<Entry>(results: Entry[], count = results.length) {
    return { count, next: null, previous: null, results };
}

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('RecycleBinTabComponent', () => {
    let fixture: ComponentFixture<RecycleBinTabComponent>;
    let httpTesting: HttpTestingController;
    let grants: [ResourceCode, ActionCode][];
    let superadmin: WritableSignal<boolean>;
    let toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };
    let confirm: ReturnType<typeof vi.fn<(options: ConfirmationDialogData) => Observable<ConfirmationResult>>>;

    beforeEach(() => {
        grants = [];
        superadmin = signal(false);
        toast = { success: vi.fn(), error: vi.fn() };
        confirm = vi.fn(() => of<ConfirmationResult>(true));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                {
                    provide: PermissionsService,
                    useValue: {
                        // Like the real service: a superadmin can do everything.
                        can: (resource: ResourceCode, action: ActionCode) =>
                            superadmin() ||
                            grants.some(
                                ([grantedResource, grantedAction]) =>
                                    grantedResource === resource && grantedAction === action
                            ),
                        get isSuperadmin(): boolean {
                            return superadmin();
                        },
                    },
                },
                { provide: ToastService, useValue: toast },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
            ],
        });
        httpTesting = TestBed.inject(HttpTestingController);
    });

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => {
        httpTesting.verify();
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    function grant(resource: ResourceCode, ...actions: ActionCode[]): void {
        grants = [
            [resource, ActionCode.Read],
            ...actions.map((action): [ResourceCode, ActionCode] => [resource, action]),
        ];
    }

    function open(tab: RecycleBinTabKey): HTMLElement {
        fixture = TestBed.createComponent(RecycleBinTabComponent);
        fixture.componentRef.setInput('recycleBinTab', tab);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function openFlowsWith(entries: ReturnType<typeof entry>[]): HTMLElement {
        const element = open('flows');
        httpTesting.expectOne(FLOWS_LIST).flush(page(entries));
        fixture.detectChanges();
        return element;
    }

    function click(element: HTMLElement, selector: string): void {
        element.querySelector<HTMLElement>(selector)?.click();
        fixture.detectChanges();
    }

    function checkRow(element: HTMLElement, index: number): void {
        element.querySelectorAll<HTMLInputElement>('.table-row app-checkbox input')[index].click();
        fixture.detectChanges();
    }

    function rowNames(element: HTMLElement): string[] {
        return Array.from(element.querySelectorAll('.bin-name-text'), (cell) => cell.textContent?.trim() ?? '');
    }

    function search(term: string): void {
        fixture.debugElement.query(By.directive(SearchComponent)).componentInstance.searchTerm.set(term);
        fixture.detectChanges();
    }

    function table(): RecycleBinTableComponent {
        return fixture.debugElement.query(By.directive(RecycleBinTableComponent)).componentInstance;
    }

    function chooseKind(value: string | null): void {
        table().kindFilterChanged.emit(value);
        fixture.detectChanges();
    }

    function chooseCount(value: string | null): void {
        table().countFilterChanged.emit(value);
        fixture.detectChanges();
    }

    function requestPage(pageNumber: number): void {
        table().pageRequested.emit(pageNumber);
    }

    function flows(count: number, firstId: number): ReturnType<typeof entry>[] {
        return Array.from({ length: count }, (_, index) => entry(firstId + index, `Flow ${firstId + index}`));
    }

    it.each<[string, ActionCode[], boolean, boolean, boolean]>([
        ['READ only', [], false, false, false],
        ['CREATE', [ActionCode.Create], false, true, false],
        // Deleting forever is superadmin-only, whatever the role's DELETE grants.
        ['DELETE', [ActionCode.Delete], false, false, false],
        ['CREATE and DELETE', [ActionCode.Create, ActionCode.Delete], false, true, false],
        ['superadmin', [], true, true, true],
    ])('offers a user with %s only the actions they may take', (_case, actions, isSuperadmin, canRestore, canPurge) => {
        superadmin.set(isSuperadmin);
        grant(ResourceCode.Flows, ...actions);
        const element = openFlowsWith([entry(5, 'Report')]);

        expect(element.querySelector(ROW_RESTORE) !== null).toBe(canRestore);
        expect(element.querySelector(ROW_DELETE) !== null).toBe(canPurge);
        expect(element.querySelector('app-checkbox') !== null).toBe(canRestore || canPurge);
        if (!canRestore && !canPurge) return;

        checkRow(element, 0);

        expect(element.querySelector(RESTORE_SELECTED) !== null).toBe(canRestore);
        expect(element.querySelector(DELETE_SELECTED) !== null).toBe(canPurge);
    });

    it('restores the selected rows of the bin shown by id and reloads that bin', () => {
        const mcpBin = MCP_TOOLS_BIN;
        grant(ResourceCode.Tools, ActionCode.Create);
        const element = open('tools');
        httpTesting.expectOne(listUrl(PYTHON_TOOLS_BIN)).flush(page([]));
        fixture.detectChanges();
        chooseKind('mcp_tool');
        httpTesting.expectOne(listUrl(mcpBin)).flush(page([entry(4, 'Search'), entry(5, 'Fetch'), entry(6, 'Crawl')]));
        fixture.detectChanges();
        checkRow(element, 0);
        checkRow(element, 1);

        click(element, RESTORE_SELECTED);

        expect(confirm).not.toHaveBeenCalled();
        const request = httpTesting.expectOne({ method: 'POST', url: `${mcpBin}restore/` });
        expect(request.request.body).toEqual({ ids: [4, 5] });
        request.flush({ restored: [], failed: [] });
        httpTesting.expectOne(listUrl(mcpBin)).flush(page([]));
    });

    it('purges a row only after the confirmation, and a cancel sends nothing', () => {
        superadmin.set(true);
        grant(ResourceCode.Flows);
        const element = openFlowsWith([entry(5, 'Report')]);

        confirm.mockReturnValueOnce(of<ConfirmationResult>('close'));
        click(element, ROW_DELETE);
        httpTesting.expectNone({ method: 'POST' });

        click(element, ROW_DELETE);
        expect(confirm.mock.calls[1][0]).toMatchObject({ type: 'danger' });
        const request = httpTesting.expectOne({ method: 'POST', url: `${FLOWS_BIN}purge/` });
        expect(request.request.body).toEqual({ ids: [5] });
        request.flush({ purged: [5], failed: [] });
        httpTesting.expectOne(FLOWS_LIST).flush(page([]));
    });

    it('offers the delete-forever action once the user turns superadmin, with no reload', () => {
        grant(ResourceCode.Flows, ActionCode.Create);
        const element = openFlowsWith([entry(5, 'Report')]);
        expect(element.querySelector(ROW_DELETE)).toBeNull();

        superadmin.set(true);
        fixture.detectChanges();

        expect(element.querySelector(ROW_DELETE)).not.toBeNull();
    });

    it('restores a single row by id without asking, and reloads the bin', () => {
        grant(ResourceCode.Flows, ActionCode.Create);
        const element = openFlowsWith([entry(5, 'Report')]);

        click(element, ROW_RESTORE);

        expect(confirm).not.toHaveBeenCalled();
        const request = httpTesting.expectOne({ method: 'POST', url: `${FLOWS_BIN}restore/` });
        expect(request.request.body).toEqual({ ids: [5] });
        request.flush({
            restored: [{ id: 5, name: 'Report #2', renamed_from: 'Report', links_restored: false }],
            failed: [],
        });
        httpTesting.expectOne(FLOWS_LIST).flush(page([]));
    });

    it('refreshes the secret pickers after a secret is restored, so it stops reading as binned', () => {
        grant(ResourceCode.Secrets, ActionCode.Create);
        const secretsBin = `${API_URL}secrets/recycle-bin/`;
        const element = open('secrets');
        httpTesting.expectOne(listUrl(secretsBin)).flush(page([entry(3, 'API key')]));
        fixture.detectChanges();

        click(element, ROW_RESTORE);
        httpTesting.expectOne({ method: 'POST', url: `${secretsBin}restore/` }).flush({
            restored: [{ id: 3, name: 'API key', renamed_from: null, links_restored: true }],
            failed: [],
        });

        // The tab's own reload, and the pickers' cache: the live list and the bin list.
        httpTesting.expectOne(listUrl(secretsBin)).flush(page([]));
        httpTesting.expectOne(`${API_URL}secrets/`).flush({ results: [] });
        httpTesting.expectOne(`${secretsBin}?limit=100&offset=0`).flush(page([]));
    });

    it('reloads after a 404, since the item is gone from the bin', () => {
        grant(ResourceCode.Flows, ActionCode.Create);
        const element = openFlowsWith([entry(5, 'Report')]);

        click(element, ROW_RESTORE);
        httpTesting.expectOne({ method: 'POST', url: `${FLOWS_BIN}restore/` }).flush(
            {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'Not found.', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );

        expect(toast.error).toHaveBeenCalledOnce();
        httpTesting.expectOne(FLOWS_LIST).flush(page([]));
    });

    it('leaves a 403 to the forbidden interceptor: no toast and no reload', () => {
        grant(ResourceCode.Flows, ActionCode.Create);
        const element = openFlowsWith([entry(5, 'Report')]);

        click(element, ROW_RESTORE);
        httpTesting.expectOne({ method: 'POST', url: `${FLOWS_BIN}restore/` }).flush(
            {
                type: 'client_error',
                errors: [{ code: 'permission_denied', detail: 'Forbidden', attr: null, context: null }],
            },
            { status: 403, statusText: 'Forbidden' }
        );

        expect(toast.error).not.toHaveBeenCalled();
        httpTesting.expectNone(FLOWS_LIST);
    });

    it('deletes the selected rows only after the confirmation, and a cancel sends nothing', () => {
        superadmin.set(true);
        grant(ResourceCode.Flows);
        const element = openFlowsWith([entry(5, 'Report'), entry(6, 'Digest'), entry(7, 'Sync')]);
        checkRow(element, 0);
        checkRow(element, 1);

        confirm.mockReturnValueOnce(of<ConfirmationResult>(false));
        click(element, DELETE_SELECTED);
        httpTesting.expectNone({ method: 'POST' });

        click(element, DELETE_SELECTED);
        expect(confirm.mock.calls[1][0]).toMatchObject({ type: 'danger' });
        const request = httpTesting.expectOne({ method: 'POST', url: `${FLOWS_BIN}purge/` });
        expect(request.request.body).toEqual({ ids: [5, 6] });
        request.flush({ purged: [5], failed: [{ id: 6, name: 'Digest', message: 'It is locked.' }] });
        httpTesting.expectOne(FLOWS_LIST).flush(page([entry(6, 'Digest'), entry(7, 'Sync')]));
    });

    it('drops the selection when the Tools tab switches bins, so no id goes to the other bin', () => {
        grant(ResourceCode.Tools, ActionCode.Create);
        const element = open('tools');
        httpTesting.expectOne(listUrl(PYTHON_TOOLS_BIN)).flush(page([entry(1, 'Parser')]));
        fixture.detectChanges();
        checkRow(element, 0);

        chooseKind('mcp_tool');

        expect(element.querySelector(RESTORE_SELECTED)).toBeNull();
        httpTesting.expectOne(listUrl(MCP_TOOLS_BIN)).flush(page([entry(1, 'Search')]));
        fixture.detectChanges();
        expect(rowNames(element)).toEqual(['Search']);
    });

    it('asks the server for one item type on the Files tab, from the first page', () => {
        grant(ResourceCode.Files);
        open('files');
        httpTesting.expectOne(FILES_LIST).flush(page([storageEntry(1, 'docs/report.pdf')]));
        fixture.detectChanges();

        chooseKind('folder');

        httpTesting
            .expectOne(listUrl(`${API_URL}storage/recycle-bin/`, '&item_type=folder'))
            .flush(page([storageEntry(2, 'docs/old/')]));
    });

    it('asks the server for flows with / without nodes, and drops the selection', () => {
        grant(ResourceCode.Flows, ActionCode.Create);
        const element = openFlowsWith([
            { ...entry(5, 'Report'), contents_total: 2 },
            { ...entry(7, 'Daily report'), contents_total: 0 },
        ]);
        checkRow(element, 0);

        chooseCount('some');
        expect(element.querySelector(RESTORE_SELECTED)).toBeNull();
        httpTesting
            .expectOne(listUrl(FLOWS_BIN, '&contents=some'))
            .flush(page([{ ...entry(5, 'Report'), contents_total: 2 }]));
        fixture.detectChanges();
        expect(rowNames(element)).toEqual(['Report']);

        chooseCount('none');
        httpTesting.expectOne(listUrl(FLOWS_BIN, '&contents=none')).flush(page([]));

        chooseCount(null);
        httpTesting.expectOne(FLOWS_LIST).flush(page([]));
    });

    it('sorts by the clicked date column, flipping only that column, on its first click', () => {
        grant(ResourceCode.Flows);
        const element = openFlowsWith([entry(5, 'Newer'), entry(6, 'Older')]);
        const headers = (): NodeListOf<HTMLButtonElement> =>
            element.querySelectorAll<HTMLButtonElement>('.table-header .sort-header');

        headers()[1].click();
        fixture.detectChanges();
        httpTesting
            .expectOne(`${FLOWS_BIN}?limit=50&offset=0&ordering=days_left`)
            .flush(page([entry(6, 'Older'), entry(5, 'Newer')]));
        fixture.detectChanges();
        expect(rowNames(element)).toEqual(['Older', 'Newer']);

        headers()[0].click();
        fixture.detectChanges();
        httpTesting.expectOne(`${FLOWS_BIN}?limit=50&offset=0&ordering=deleted_at`).flush(page([]));
    });

    it('opens on the search and the bin a link names (?search=, ?kind=), from its first request', () => {
        grant(ResourceCode.Tools);
        fixture = TestBed.createComponent(RecycleBinTabComponent);
        fixture.componentRef.setInput('recycleBinTab', 'tools');
        fixture.componentRef.setInput('search', 'Web search');
        fixture.componentRef.setInput('kind', 'mcp_tool');
        fixture.detectChanges();

        httpTesting.expectOne(listUrl(MCP_TOOLS_BIN, '&search=Web%20search')).flush(page([entry(1, 'Web search')]));
        fixture.detectChanges();

        expect(rowNames(fixture.nativeElement as HTMLElement)).toEqual(['Web search']);
    });

    it('searches again when a link to the open tab names another item', () => {
        grant(ResourceCode.Flows);
        fixture = TestBed.createComponent(RecycleBinTabComponent);
        fixture.componentRef.setInput('recycleBinTab', 'flows');
        fixture.componentRef.setInput('search', 'Report');
        fixture.detectChanges();
        httpTesting.expectOne(listUrl(FLOWS_BIN, '&search=Report')).flush(page([entry(5, 'Report')]));
        fixture.detectChanges();

        fixture.componentRef.setInput('search', 'Digest');
        fixture.detectChanges();
        httpTesting.expectOne(listUrl(FLOWS_BIN, '&search=Digest')).flush(page([entry(6, 'Digest')]));
        fixture.detectChanges();

        expect(rowNames(fixture.nativeElement as HTMLElement)).toEqual(['Digest']);
    });

    it('asks the server to search after a typing pause, and keeps the search when sorting', () => {
        vi.useFakeTimers();
        grant(ResourceCode.Flows);
        const element = openFlowsWith([entry(5, 'Report'), entry(6, 'Digest')]);

        search('rep');
        httpTesting.expectNone(() => true);
        vi.advanceTimersByTime(300);
        httpTesting.expectOne(listUrl(FLOWS_BIN, '&search=rep')).flush(page([entry(5, 'Report')]));
        fixture.detectChanges();
        expect(rowNames(element)).toEqual(['Report']);

        click(element, '.table-header .sort-header');
        httpTesting.expectOne(`${FLOWS_BIN}?limit=50&offset=0&ordering=deleted_at&search=rep`).flush(page([]));
    });

    it('selects only the page shown, and reloads the same page after an action', () => {
        grant(ResourceCode.Flows, ActionCode.Create);
        const element = open('flows');
        httpTesting.expectOne(FLOWS_LIST).flush(page(flows(50, 1), 120));
        fixture.detectChanges();

        requestPage(2);
        const secondPage = `${FLOWS_BIN}?limit=50&offset=50&ordering=-deleted_at`;
        httpTesting.expectOne(secondPage).flush(page(flows(50, 51), 120));
        fixture.detectChanges();

        element.querySelector<HTMLInputElement>('.table-header app-checkbox input')!.click();
        fixture.detectChanges();
        click(element, RESTORE_SELECTED);
        const request = httpTesting.expectOne({ method: 'POST', url: `${FLOWS_BIN}restore/` });
        expect(request.request.body).toEqual({ ids: Array.from({ length: 50 }, (_, index) => 51 + index) });
        request.flush({ restored: [], failed: [] });
        httpTesting.expectOne(secondPage).flush(page(flows(20, 101), 70));
    });

    it('keeps the page when the count filter is set to the value it already has', () => {
        grant(ResourceCode.Flows);
        open('flows');
        httpTesting.expectOne(FLOWS_LIST).flush(page(flows(50, 1), 120));
        fixture.detectChanges();
        requestPage(2);
        httpTesting.expectOne(`${FLOWS_BIN}?limit=50&offset=50&ordering=-deleted_at`).flush(page(flows(50, 51), 120));

        table().countFilterChanged.emit(null);

        httpTesting.expectNone(() => true);
    });

    it('lets a newer load replace one still in flight, so a late answer cannot overwrite it', () => {
        grant(ResourceCode.Flows);
        const element = open('flows');
        httpTesting.expectOne(FLOWS_LIST).flush(page(flows(50, 1), 120));
        fixture.detectChanges();

        requestPage(2);
        const older = httpTesting.expectOne(`${FLOWS_BIN}?limit=50&offset=50&ordering=-deleted_at`);
        requestPage(3);
        const newer = httpTesting.expectOne(`${FLOWS_BIN}?limit=50&offset=100&ordering=-deleted_at`);

        expect(older.cancelled).toBe(true);
        newer.flush(page([entry(101, 'Newest page')], 120));
        fixture.detectChanges();
        // A late answer to the cancelled request has nowhere to go.
        expect(() => older.flush(page(flows(50, 51), 120))).toThrow();
        fixture.detectChanges();
        expect(rowNames(element)).toEqual(['Newest page']);
    });

    it('starts from the first page again when the search changes', () => {
        vi.useFakeTimers();
        grant(ResourceCode.Flows);
        open('flows');
        httpTesting.expectOne(FLOWS_LIST).flush(page(flows(50, 1), 120));
        fixture.detectChanges();
        requestPage(3);
        httpTesting.expectOne(`${FLOWS_BIN}?limit=50&offset=100&ordering=-deleted_at`).flush(page(flows(20, 101), 120));
        fixture.detectChanges();

        search('flow');
        vi.advanceTimersByTime(300);
        httpTesting.expectOne(listUrl(FLOWS_BIN, '&search=flow')).flush(page([]));
    });

    describe('contents the user may not read', () => {
        const SURFACES_LIST = listUrl(`${API_URL}surfaces/recycle-bin/`);

        function openSurfaceWith(total: number, hiddenContents: { kind: string; count: number }[]): HTMLElement {
            grant(ResourceCode.Surfaces);
            const element = open('surfaces');
            httpTesting.expectOne(SURFACES_LIST).flush(
                page([
                    {
                        ...entry(7, 'Support chat'),
                        contents: [{ name: 'Parser', kind: 'python_tool' }],
                        hidden_contents: hiddenContents,
                        contents_total: total,
                    },
                ])
            );
            fixture.detectChanges();
            click(element, 'button.bin-name');
            return element;
        }

        it.each([
            ['"Show all 3" for the named ones not listed yet', 5, 'Show all 3'],
            ['nothing more to load when everything left is hidden', 3, null],
        ])('1 listed and 2 hidden of two kinds: %s', (_description, total, showAllText) => {
            const element = openSurfaceWith(total, [
                { kind: 'mcp_tool', count: 1 },
                { kind: 'python_tool', count: 1 },
            ]);

            const showAll = element.querySelector('.flow-node-list__more--action');
            expect(showAll?.textContent?.trim() ?? null).toBe(showAllText);
        });

        it('takes the hidden count "Show all" sends, so a content hidden meanwhile is not offered again', () => {
            const element = openSurfaceWith(3, [{ kind: 'mcp_tool', count: 1 }]);

            click(element, '.flow-node-list__more--action');
            httpTesting.expectOne(`${API_URL}surfaces/7/recycle-bin-contents/`).flush({
                contents: [{ name: 'Parser', kind: 'python_tool' }],
                hidden_contents: [{ kind: 'mcp_tool', count: 2 }],
                contents_total: 3,
            });
            fixture.detectChanges();

            expect(element.querySelectorAll('.flow-node-list__row').length).toBe(1);
            expect(element.querySelector('.flow-node-list__more--action')).toBeNull();
        });
    });
});
