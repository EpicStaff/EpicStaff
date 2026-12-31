import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import {
    ConfirmationDialogData,
    ConfirmationDialogService,
    ConfirmationResult,
    SearchComponent,
} from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import {
    BinnedModelConfigsService,
    DecisionConfigStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
} from '@shared/services';
import { Observable, of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { ElevenLabsRealtimeConfigStorageService } from '../../../configure-models/services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../../configure-models/services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../../configure-models/services/llms/openai-realtime-config-storage.service';
import { GetRecycleBinDetailResponse, RecycleBinTabKey } from '../../models/recycle-bin.model';
import { RecycleBinReloadService } from '../../services/recycle-bin-reload.service';
import { RecycleBinTableComponent } from '../recycle-bin-table/recycle-bin-table.component';
import { RecycleBinTabComponent } from './recycle-bin-tab.component';

const API_URL = 'http://api/';
const FLOWS_BIN = `${API_URL}graphs/recycle-bin/`;
const VERSIONS_BIN = `${API_URL}flow-versions-bin/recycle-bin/`;
const VENVS_BIN = `${API_URL}venvs/recycle-bin/`;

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
    overrides: {
        deleted_at?: string;
        days_left?: number;
        details?: GetRecycleBinDetailResponse[];
        owner_in_bin?: boolean;
        owner_id?: number | null;
        missing_custom_libraries?: string[];
    } = {}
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
        contents_counts: [] as { kind: string; count: number }[],
        owner_in_bin: false,
        owner_id: null as number | null,
        ...overrides,
    };
}

/** The ids of the flows the version entries below belong to: one flow per name here. */
const FLOW_IDS: Record<string, number> = {
    'Lead Router': 101,
    Digest: 102,
    Sync: 103,
};

/** A flow version's entry: the bin names its flow in the `Flow` detail line and sends its id as `owner_id`. */
function versionEntry(id: number, name: string, flow: string, ownerInBin = false) {
    return entry(id, name, {
        details: [{ label: 'Flow', value: flow, format: 'text' }],
        owner_in_bin: ownerInBin,
        owner_id: FLOW_IDS[flow],
    });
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

/** Where the link of a "flow created" toast lands. */
@Component({ template: '' })
class FlowPageStub {}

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
                provideRouter([{ path: 'flows/:id', component: FlowPageStub }]),
                { provide: ConfigService, useValue: { apiUrl: API_URL, isRealtimeEnabled: false } },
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
                // The page provides it, for its "Empty recycle bin".
                RecycleBinReloadService,
            ],
        });
        httpTesting = TestBed.inject(HttpTestingController);
    });

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        try {
            httpTesting.verify();
        } finally {
            // A request a failing test left open must not stop the next test from configuring TestBed.
            TestBed.resetTestingModule();
        }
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

    /** The column titles, in order. */
    function headerTexts(element: HTMLElement): string[] {
        return Array.from(
            element.querySelectorAll('.table-header > .table-cell'),
            (cell) => cell.textContent?.trim() ?? ''
        );
    }

    /** What each cell of a row shows, in column order. */
    function rowTexts(element: HTMLElement, index: number): string[] {
        return Array.from(
            element.querySelectorAll('.table-row')[index].querySelectorAll(':scope > .table-cell'),
            (cell) => cell.textContent?.trim() ?? ''
        );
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

    describe('AI models tab', () => {
        const LLM_BIN = `${API_URL}llm-configs/recycle-bin/`;
        /** The lists the pickers read: the live ones, and the binned names (`…/recycle-bin/`). */
        const PICKER_LISTS = [
            'llm-configs/',
            'embedding-configs/',
            'decision-configs/',
            'openai-realtime-configs/',
            'elevenlabs-realtime-configs/',
            'gemini-realtime-configs/',
            'llm-configs/recycle-bin/',
        ];

        /** What pickers opened before and after the action read. */
        function loadPickerLists(): void {
            TestBed.inject(LlmConfigStorageService).getAllConfigs().subscribe();
            TestBed.inject(EmbeddingConfigStorageService).getAllConfigs().subscribe();
            TestBed.inject(DecisionConfigStorageService).getAllConfigs().subscribe();
            TestBed.inject(OpenAIRealtimeConfigStorageService).getAllConfigs().subscribe();
            TestBed.inject(ElevenLabsRealtimeConfigStorageService).getAllConfigs().subscribe();
            TestBed.inject(GeminiRealtimeConfigStorageService).getAllConfigs().subscribe();
            TestBed.inject(BinnedModelConfigsService).load('llm').subscribe();
        }

        /** Answers the picker lists that were asked for, and names them. */
        function answerPickerLists(): string[] {
            // One of the services writes its query into the URL itself.
            const pathOf = (url: string): string => url.slice(API_URL.length).split('?')[0];
            return httpTesting
                .match((request) => PICKER_LISTS.includes(pathOf(request.url)))
                .map((request) => {
                    request.flush(page([]));
                    return pathOf(request.request.url);
                });
        }

        /** The tab on one binned LLM config, with every picker list already cached. */
        function openWithCachedLists(): HTMLElement {
            loadPickerLists();
            answerPickerLists();
            loadPickerLists();
            expect(answerPickerLists()).toEqual([]);
            const element = open('ai-models');
            httpTesting.expectOne(listUrl(LLM_BIN)).flush(page([entry(3, 'Main')]));
            fixture.detectChanges();
            return element;
        }

        function expectPickerListsLoadAgain(): void {
            loadPickerLists();
            expect(answerPickerLists().sort()).toEqual([...PICKER_LISTS].sort());
        }

        it('lets the pickers load their lists again after a restore, the defaults staying as they are', () => {
            grant(ResourceCode.LlmConfigs, ActionCode.Create);
            const element = openWithCachedLists();

            click(element, ROW_RESTORE);
            httpTesting.expectOne({ method: 'POST', url: `${LLM_BIN}restore/` }).flush({
                restored: [{ id: 3, name: 'Main', renamed_from: null, links_restored: true }],
                failed: [],
            });
            httpTesting.expectOne(listUrl(LLM_BIN)).flush(page([]));

            expectPickerListsLoadAgain();
        });

        // Only a permanent delete clears the default roles that used the config.
        it.each([
            {
                action: 'purge',
                act: (element: HTMLElement): void => {
                    click(element, ROW_DELETE);
                    httpTesting
                        .expectOne({ method: 'POST', url: `${LLM_BIN}purge/` })
                        .flush({ purged: [3], failed: [] });
                },
            },
            {
                action: '"Empty recycle bin" of the page',
                act: (): void => {
                    TestBed.inject(RecycleBinReloadService).request();
                    fixture.detectChanges();
                    // It empties the secrets too, whose pickers load again.
                    httpTesting.match((request) => request.url.startsWith(`${API_URL}secrets/`));
                },
            },
        ])('also reloads the default models after a $action', ({ act }) => {
            superadmin.set(true);
            const element = openWithCachedLists();

            act(element);

            httpTesting.expectOne(listUrl(LLM_BIN)).flush(page([]));
            httpTesting.expectOne(`${API_URL}default-models/`).flush({});
            expectPickerListsLoadAgain();
        });

        // While voice is off the server has no voice bins and answers 404 for them.
        it('opens a link to a voice kind on the LLM bin while voice is off', () => {
            grant(ResourceCode.LlmConfigs);
            fixture = TestBed.createComponent(RecycleBinTabComponent);
            fixture.componentRef.setInput('recycleBinTab', 'ai-models');
            fixture.componentRef.setInput('kind', 'openai_realtime_config');
            fixture.detectChanges();

            httpTesting.expectOne(listUrl(LLM_BIN)).flush(page([]));
        });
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

    describe('Flows tab: nodes and versions apart', () => {
        /** A flow with 4 nodes of two kinds and 3 versions; the list names one of each. */
        const REPORT = {
            ...entry(5, 'Report'),
            contents: [
                { name: 'Parse', kind: 'python' },
                { name: 'Before launch', kind: 'flow_version' },
            ],
            contents_total: 7,
            contents_counts: [
                { kind: 'task', count: 3 },
                { kind: 'python', count: 1 },
                { kind: 'flow_version', count: 3 },
            ],
        };

        function contentLists(element: HTMLElement): HTMLElement[] {
            return Array.from(element.querySelectorAll<HTMLElement>('app-flow-node-list'));
        }

        function namesIn(list: HTMLElement): string[] {
            return Array.from(
                list.querySelectorAll('.flow-node-list__node-name'),
                (name) => name.textContent?.trim() ?? ''
            );
        }

        it('counts the nodes and the versions of each flow in their own columns', () => {
            grant(ResourceCode.Flows);
            const element = openFlowsWith([REPORT, entry(6, 'Empty')]);

            expect(headerTexts(element)).toEqual(['Name', 'Nodes', 'Versions', 'Deleted at', 'Days left']);
            expect(rowTexts(element, 0).slice(1, -2)).toEqual(['4', '3']);
            expect(rowTexts(element, 1).slice(1, -2)).toEqual(['0', '0']);
        });

        it('lists the nodes and the versions of an expanded flow apart, and "Show all" loads the row once and fills both', () => {
            grant(ResourceCode.Flows);
            const element = openFlowsWith([REPORT]);
            click(element, 'button.bin-name');

            const moreTexts = (): (string | null)[] =>
                contentLists(element).map(
                    (list) => list.querySelector('.flow-node-list__more')?.textContent?.trim() ?? null
                );
            expect(contentLists(element).map(namesIn)).toEqual([['Parse'], ['Before launch']]);
            // Nodes: 4 counted, 1 named; versions: 3 counted, 1 named.
            expect(moreTexts()).toEqual(['Show all 4', 'Show all 3']);

            click(element, '.flow-node-list__more--action');
            httpTesting.expectOne(`${API_URL}graphs/5/recycle-bin-contents/`).flush({
                contents: [
                    { name: 'Parse', kind: 'python' },
                    { name: 'Write', kind: 'task' },
                    { name: 'Send', kind: 'task' },
                    { name: 'Check', kind: 'task' },
                    { name: 'Before launch', kind: 'flow_version' },
                    { name: 'After launch', kind: 'flow_version' },
                    { name: 'Hotfix', kind: 'flow_version' },
                ],
                hidden_contents: [],
                contents_total: 7,
            });
            fixture.detectChanges();

            expect(contentLists(element).map(namesIn)).toEqual([
                ['Parse', 'Write', 'Send', 'Check'],
                ['Before launch', 'After launch', 'Hotfix'],
            ]);
            expect(moreTexts()).toEqual([null, null]);
        });
    });

    describe('Virtual environments tab', () => {
        function openVenvsWith(entries: ReturnType<typeof entry>[]): HTMLElement {
            grant(ResourceCode.Venvs, ActionCode.Create);
            fixture = TestBed.createComponent(RecycleBinTabComponent);
            fixture.componentRef.setInput('recycleBinTab', 'virtual-environments');
            fixture.detectChanges();
            httpTesting.expectOne(listUrl(VENVS_BIN)).flush(page(entries));
            fixture.detectChanges();
            return fixture.nativeElement as HTMLElement;
        }

        it('asks before a venv comes back without its deleted libraries, and a cancel restores nothing', () => {
            confirm.mockReturnValue(of<ConfirmationResult>(false));
            const element = openVenvsWith([entry(5, 'data', { missing_custom_libraries: ['lib-a'] })]);

            click(element, ROW_RESTORE);

            expect(confirm).toHaveBeenCalledOnce();
            expect(confirm.mock.calls[0][0].message).toContain('lib-a');
            httpTesting.expectNone({ method: 'POST' });
        });

        it('restores it once confirmed', () => {
            const element = openVenvsWith([entry(5, 'data', { missing_custom_libraries: ['lib-a'] })]);

            click(element, ROW_RESTORE);

            const restore = httpTesting.expectOne({ method: 'POST', url: `${VENVS_BIN}restore/` });
            expect(restore.request.body).toEqual({ ids: [5] });
            restore.flush({
                restored: [{ id: 5, name: 'data', renamed_from: null, links_restored: true, created_flow: null }],
                failed: [],
            });
            httpTesting.expectOne(listUrl(VENVS_BIN)).flush(page([]));
        });
    });

    describe('Flow versions tab', () => {
        const VERSIONS_LIST = listUrl(VERSIONS_BIN);

        function openVersionsWith(entries: ReturnType<typeof entry>[]): HTMLElement {
            grant(ResourceCode.Flows, ActionCode.Create);
            fixture = TestBed.createComponent(RecycleBinTabComponent);
            fixture.componentRef.setInput('recycleBinTab', 'flow-versions');
            fixture.detectChanges();
            httpTesting.expectOne(VERSIONS_LIST).flush(page(entries));
            fixture.detectChanges();
            return fixture.nativeElement as HTMLElement;
        }

        function selectAll(element: HTMLElement): void {
            element.querySelector<HTMLInputElement>('.table-header app-checkbox input')!.click();
            fixture.detectChanges();
        }

        /** Runs the link of the one success toast and waits for the navigation. */
        async function followToastLink(): Promise<void> {
            expect(toast.success).toHaveBeenCalledOnce();
            const options = toast.success.mock.calls[0][3];
            expect(options?.action).toBeDefined();
            options.action.run();
            await fixture.whenStable();
        }

        it('restores a version of a live flow straight away, through the version bin', () => {
            const element = openVersionsWith([versionEntry(8, 'v3 before refactor', 'Lead Router')]);

            click(element, ROW_RESTORE);

            expect(confirm).not.toHaveBeenCalled();
            const restore = httpTesting.expectOne({ method: 'POST', url: `${VERSIONS_BIN}restore/` });
            expect(restore.request.body).toEqual({ ids: [8] });
            restore.flush({
                restored: [
                    { id: 8, name: 'v3 before refactor', renamed_from: null, links_restored: true, created_flow: null },
                ],
                failed: [],
            });
            httpTesting.expectOne(VERSIONS_LIST).flush(page([]));
        });

        it('asks before a version whose flow is in the recycle bin becomes a new flow, and a cancel restores nothing', () => {
            confirm.mockReturnValue(of<ConfirmationResult>(false));
            const element = openVersionsWith([versionEntry(8, 'v3 before refactor', 'Lead Router', true)]);

            click(element, ROW_RESTORE);

            expect(confirm).toHaveBeenCalledOnce();
            const message = confirm.mock.calls[0][0].message;
            expect(message).toContain('v3 before refactor');
            expect(message).toContain('Lead Router');
            httpTesting.expectNone({ method: 'POST' });
        });

        it('restores it as a new flow once confirmed, and the toast links to that flow', async () => {
            const element = openVersionsWith([versionEntry(8, 'v3 before refactor', 'Lead Router', true)]);

            click(element, ROW_RESTORE);
            const restore = httpTesting.expectOne({ method: 'POST', url: `${VERSIONS_BIN}restore/` });
            expect(restore.request.body).toEqual({ ids: [8] });
            restore.flush({
                restored: [
                    {
                        id: 8,
                        name: 'v3 before refactor',
                        renamed_from: null,
                        links_restored: true,
                        created_flow: { id: 42, name: 'Lead Router from v3 before refactor' },
                    },
                ],
                failed: [],
            });
            httpTesting.expectOne(VERSIONS_LIST).flush(page([]));

            expect(toast.success.mock.calls[0][0]).toContain('Lead Router from v3 before refactor');
            await followToastLink();
            expect(TestBed.inject(Router).url).toBe('/flows/42');
        });

        it('asks once for a whole selection with versions of binned flows, then restores them all', () => {
            const element = openVersionsWith([
                versionEntry(1, 'v1', 'Lead Router', true),
                versionEntry(2, 'v2', 'Digest', true),
                versionEntry(3, 'v3', 'Sync'),
            ]);
            selectAll(element);

            click(element, RESTORE_SELECTED);

            expect(confirm).toHaveBeenCalledOnce();
            const restore = httpTesting.expectOne({ method: 'POST', url: `${VERSIONS_BIN}restore/` });
            expect(restore.request.body).toEqual({ ids: [1, 2, 3] });
            restore.flush({ restored: [], failed: [] });
            httpTesting.expectOne(VERSIONS_LIST).flush(page([]));
        });

        it('links the bulk toast to the one new flow two versions of the same binned flow created', async () => {
            const element = openVersionsWith([
                versionEntry(1, 'v1', 'Lead Router', true),
                versionEntry(2, 'v2', 'Lead Router', true),
            ]);
            selectAll(element);

            click(element, RESTORE_SELECTED);
            const createdFlow = { id: 42, name: 'Lead Router from v2' };
            httpTesting.expectOne({ method: 'POST', url: `${VERSIONS_BIN}restore/` }).flush({
                restored: [
                    { id: 1, name: 'v1', renamed_from: null, links_restored: true, created_flow: createdFlow },
                    { id: 2, name: 'v2', renamed_from: null, links_restored: true, created_flow: createdFlow },
                ],
                failed: [],
            });
            httpTesting.expectOne(VERSIONS_LIST).flush(page([]));

            await followToastLink();
            expect(TestBed.inject(Router).url).toBe('/flows/42');
        });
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
