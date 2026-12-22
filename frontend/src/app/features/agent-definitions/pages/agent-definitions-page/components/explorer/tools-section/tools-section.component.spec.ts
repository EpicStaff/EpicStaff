import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode } from '@shared/models';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../../services/config';
import { ToastService } from '../../../../../../../services/notifications';
import { ToolListRow } from '../../../../../../tools/models/tool-list.model';
import { CustomToolsPort } from '../../../../../../tools/services/ports/custom-tools.port';
import { McpToolsPort } from '../../../../../../tools/services/ports/mcp-tools.port';
import { BranchTreeNode } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../../../../services/explorer-tool-actions.service';
import { ExplorerToolsStore } from '../../../../../services/explorer-tools-store.service';
import {
    customRows,
    isToolListRequest,
    offsetOf,
    queryOf,
    toolListPage,
    toolRow,
} from '../../../../../services/explorer-tools-store.testing';
import { SurfaceCatalogsStore } from '../../../../../services/surface-catalogs-store.service';
import { ToolsSectionComponent } from './tools-section.component';

const PYTHON_URL = '/api/python-code-tool/';
const MCP_URL = '/api/mcp-tools/';
const LABELS_URL = '/api/tool-labels/';
const PYTHON_EXPORT_URL = `${PYTHON_URL}export-jobs/`;
const MCP_EXPORT_URL = `${MCP_URL}export-jobs/`;
const MIXED_EXPORT_URL = '/api/tools/export-jobs/';
const EXPORT_URLS = [PYTHON_EXPORT_URL, MCP_EXPORT_URL, MIXED_EXPORT_URL];

const PARSER = toolRow('custom', 1, 'Parser');
const REPORT = toolRow('custom', 3, 'Report');
const WEB_SEARCH = toolRow('custom', 2, 'Web search', { built_in: true });
/** Shares its id with the Python tool "Parser". */
const SLACK = toolRow('mcp', 1, 'Slack');

// jsdom has no ResizeObserver; the tooltips and buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const page = <T>(results: T[]) => ({ count: results.length, next: null, previous: null, results });

const isGet = (url: string) => (request: { method: string; url: string }) =>
    request.method === 'GET' && request.url === url;

describe('ToolsSectionComponent export and import', () => {
    let fixture: ComponentFixture<ToolsSectionComponent>;
    let host: HTMLElement;
    let backend: HttpTestingController;
    let tools: ExplorerToolsStore;
    let pageStore: AgentsPageStore;
    let toast: ToastService;
    let opened: BranchTreeNode[];

    beforeEach(() => {
        localStorage.clear();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                AgentsPageStore,
                SurfaceCatalogsStore,
                ExplorerToolsStore,
                CustomToolsPort,
                McpToolsPort,
                ExplorerToolActionsService,
            ],
        });
        // A role holding every permission; a tool whose row carries its own actions is judged on those.
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: null,
            permissions: '*',
        });
        backend = TestBed.inject(HttpTestingController);
        tools = TestBed.inject(ExplorerToolsStore);
        pageStore = TestBed.inject(AgentsPageStore);
        toast = TestBed.inject(ToastService);
        vi.spyOn(toast, 'success');
        vi.spyOn(toast, 'error');
        fixture = TestBed.createComponent(ToolsSectionComponent);
        host = fixture.nativeElement as HTMLElement;
        document.body.appendChild(host);
        opened = [];
        fixture.componentInstance.selectNode.subscribe((node) => opened.push(node));
    });

    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    /** Waits for the tool list request(s) a load, a reload or a filter change makes (past the 250 ms pause). */
    async function toolListRequests(): Promise<TestRequest[]> {
        fixture.detectChanges();
        return vi.waitFor(() => {
            const requests = backend.match(isToolListRequest);
            expect(requests).not.toEqual([]);
            return requests;
        });
    }

    /** The server holds `rows` and answers the tool list requests: the page of the rows whose name has the search. */
    async function answerTools(rows: ToolListRow[]): Promise<void> {
        for (const request of await toolListRequests()) {
            const query = queryOf(request.request);
            const search = (query.get('search') ?? '').toLowerCase();
            const matching = rows.filter((row) => row.name.toLowerCase().includes(search));
            const offset = offsetOf(request.request);
            const end = offset + Number(query.get('limit'));
            request.flush({
                ...toolListPage(matching.slice(offset, end), {
                    count: matching.length,
                    next: end < matching.length ? `/api/tool-list/?offset=${end}` : null,
                }),
                has_tools: rows.length > 0,
                has_exportable_tools: rows.some((row) => !row.built_in),
            });
        }
        backend.match(isGet(LABELS_URL)).forEach((request) => request.flush(page([])));
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    async function startExportMode(): Promise<void> {
        await answerTools([PARSER, REPORT, WEB_SEARCH, SLACK]);
        tools.startExport();
        fixture.detectChanges();
    }

    function clickTool(name: string, modifiers: MouseEventInit = {}): void {
        const row = Array.from(host.querySelectorAll<HTMLElement>('.row__name')).find(
            (label) => label.textContent?.trim() === name
        );
        row!.dispatchEvent(new MouseEvent('click', { bubbles: true, ...modifiers }));
        fixture.detectChanges();
    }

    const checkboxes = (): HTMLInputElement[] =>
        Array.from(host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'));

    const ticked = (): (string | null)[] =>
        checkboxes()
            .filter((checkbox) => checkbox.checked)
            .map((checkbox) => checkbox.getAttribute('aria-label'));

    function barButton(label: RegExp): HTMLButtonElement {
        return Array.from(host.querySelectorAll<HTMLButtonElement>('app-export-bar button')).find((button) =>
            label.test(button.textContent!.trim())
        )!;
    }

    function clickBar(label: RegExp): void {
        barButton(label).click();
        fixture.detectChanges();
    }

    /** Types in the explorer search; the server answers for `rows`. */
    async function search(query: string, rows: ToolListRow[]): Promise<void> {
        pageStore.search.set(query);
        await answerTools(rows);
    }

    describe('ticking tools', () => {
        it('gives every tool but the built-in ones a checkbox, which ticks its tool once', async () => {
            await startExportMode();
            expect(checkboxes().map((checkbox) => checkbox.getAttribute('aria-label'))).toEqual([
                'Select Parser',
                'Select Report',
                'Select Slack',
            ]);

            checkboxes()[0].click();
            fixture.detectChanges();

            // The MCP tool with the same id stays unticked.
            expect(ticked()).toEqual(['Select Parser']);
            expect(tools.toolsToExport().map((tool) => tool.name)).toEqual(['Parser']);
        });

        it.each<[string, MouseEventInit]>([
            ['a click', {}],
            ['Ctrl + click', { ctrlKey: true }],
            ['Shift + click', { shiftKey: true }],
        ])('%s on a row only ticks it, and does nothing on a built-in tool', async (_description, modifiers) => {
            await startExportMode();

            clickTool('Report');
            clickTool('Slack', modifiers);
            clickTool('Web search', modifiers);

            expect(ticked()).toEqual(['Select Report', 'Select Slack']);
            expect(tools.toolsToExport().map((tool) => tool.name)).toEqual(['Report', 'Slack']);
            expect(tools.selectedTools()).toEqual([]);
            expect(opened).toEqual([]);
        });

        it('selects all the tools shown on top of the hidden ticks, and deselects all of them', async () => {
            const rows = [PARSER, REPORT, WEB_SEARCH, SLACK];
            await startExportMode();
            clickTool('Report');
            // Shows the built-in "Web search" and "Slack".
            await search('c', rows);

            clickBar(/^Select all$/);
            // Ticking all asks the server for every tool matching the search.
            await answerTools(rows);
            await search('', rows);
            expect(tools.toolsToExport().map((tool) => tool.name)).toEqual(['Report', 'Slack']);

            await search('c', rows);
            clickBar(/^Deselect all$/);
            expect(tools.toolsToExport()).toEqual([]);
        });

        it('leaves a ticked tool that no longer exists out of the count', async () => {
            await startExportMode();
            clickTool('Report');
            clickTool('Slack');
            expect(barButton(/^Export/).textContent).toContain('2');

            tools.reload();
            await answerTools([PARSER, WEB_SEARCH, SLACK]);

            expect(barButton(/^Export/).textContent).toContain('1');
        });
    });

    describe('starting the mode', () => {
        it('opens the collapsed section with nothing ticked or multi-selected', async () => {
            await startExportMode();
            clickTool('Report');
            clickBar(/^Cancel$/);
            clickTool('Parser', { ctrlKey: true });
            expect(tools.selectedTools()).toHaveLength(1);
            if (pageStore.isSectionExpanded('tools')) pageStore.toggleSection('tools');

            tools.startExport();
            fixture.detectChanges();

            expect(ticked()).toEqual([]);
            expect(tools.selectedTools()).toEqual([]);
            expect(pageStore.isSectionExpanded('tools')).toBe(true);

            // Starting again must not collapse the open section.
            tools.startExport();
            expect(pageStore.isSectionExpanded('tools')).toBe(true);
        });

        it("leaves the agents' export mode alone, and the other way round", () => {
            tools.startExport();
            expect(pageStore.agentExportMode()).toBe(false);

            pageStore.startAgentExport();
            tools.cancelExport();
            expect([pageStore.agentExportMode(), tools.exportMode()]).toEqual([true, false]);

            tools.startExport();
            pageStore.cancelAgentExport();
            expect([pageStore.agentExportMode(), tools.exportMode()]).toEqual([false, true]);
        });
    });

    describe('exporting', () => {
        const startedExports = () => backend.match((request) => EXPORT_URLS.includes(request.url));

        it.each([
            { ticks: ['Parser', 'Report'], url: PYTHON_EXPORT_URL, body: { ids: [1, 3] } },
            { ticks: ['Slack'], url: MCP_EXPORT_URL, body: { ids: [1] } },
            {
                ticks: ['Slack', 'Report'],
                url: MIXED_EXPORT_URL,
                body: { python_code_tools: [3], mcp_tools: [1] },
            },
        ])('exports $ticks in one job, and leaves the mode once it is accepted', async ({ ticks, url, body }) => {
            await startExportMode();
            ticks.forEach((name) => clickTool(name));

            clickBar(/^Export/);
            // The server has not answered yet.
            clickBar(/^Export/);

            const started = startedExports();
            expect(started.map(({ request }) => [request.method, request.url, request.body])).toEqual([
                ['POST', url, body],
            ]);
            expect(tools.exportMode()).toBe(true);

            started[0].flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
            fixture.detectChanges();
            expect(checkboxes()).toEqual([]);
            expect(tools.toolsToExport()).toEqual([]);

            // Ends the wait for the job.
            (await vi.waitFor(() => backend.expectOne('/api/transfer-jobs/job-1/'))).flush(null, {
                status: 404,
                statusText: 'Not Found',
            });
        });

        it('cannot export with nothing ticked', async () => {
            await startExportMode();
            expect(barButton(/^Export/).disabled).toBe(true);

            clickTool('Slack');
            expect(barButton(/^Export/).disabled).toBe(false);
        });

        it('cannot export while a ticked tool does not allow Export, judged on each tool', async () => {
            await answerTools([
                toolRow('custom', 1, 'Parser', { entity_actions_allowed: [ActionCode.Read, ActionCode.Export] }),
                toolRow('custom', 3, 'Report', { entity_actions_allowed: [ActionCode.Read] }),
            ]);
            tools.startExport();
            fixture.detectChanges();
            clickTool('Parser');
            clickTool('Report');

            clickBar(/^Export/);

            expect(barButton(/^Export/).disabled).toBe(true);
            expect(startedExports()).toEqual([]);

            clickTool('Report');
            expect(barButton(/^Export/).disabled).toBe(false);
        });

        it.each([
            { status: 403, reloads: false },
            { status: 404, reloads: true },
        ])(
            'keeps the mode and the ticks when the start fails with $status; reloads the tools: $reloads',
            async ({ status, reloads }) => {
                await startExportMode();
                clickTool('Report');
                clickTool('Slack');

                clickBar(/^Export/);
                startedExports()[0].flush(null, { status, statusText: 'Refused' });
                fixture.detectChanges();

                expect(toast.error).toHaveBeenCalledOnce();
                expect(ticked()).toEqual(['Select Report', 'Select Slack']);
                if (reloads) {
                    await answerTools([PARSER, WEB_SEARCH, SLACK]);
                    expect(ticked()).toEqual(['Select Slack']);
                } else {
                    await new Promise((resolve) => setTimeout(resolve, 300));
                    backend.expectNone(isToolListRequest);
                }

                clickBar(/^Export/);
                expect(startedExports()).toHaveLength(1);
            }
        );
    });

    // The bar's pressed button goes away with it, which would drop a keyboard user's focus to the page.
    it.each([
        { from: 'the bar', returns: true },
        { from: 'another control', returns: false },
    ])('when the bar closes with the focus on $from, returns it to the menu button: $returns', async (testCase) => {
        await answerTools([PARSER]);
        const menuButton = document.createElement('button');
        const otherControl = document.createElement('input');
        document.body.append(menuButton, otherControl);
        menuButton.focus();
        tools.startExport();
        fixture.detectChanges();

        (testCase.returns ? barButton(/^Cancel$/) : otherControl).focus();
        clickBar(/^Cancel$/);

        expect(host.querySelector('app-export-bar')).toBeNull();
        expect(document.activeElement).toBe(testCase.returns ? menuButton : otherControl);
        menuButton.remove();
        otherControl.remove();
    });

    it('inspects the picked file, imports it with its labels, then reports success and reloads', async () => {
        await answerTools([PARSER]);
        const picker = document.createElement('input');
        vi.spyOn(picker, 'click').mockImplementation(() => undefined);
        const createElement = vi.spyOn(document, 'createElement').mockReturnValueOnce(picker);
        TestBed.inject(ExplorerToolActionsService).importTools();
        createElement.mockRestore();
        const file = new File([JSON.stringify({ main_entity: 'Tools', version: 1 })], 'tools.json');
        Object.defineProperty(picker, 'files', { value: [file] });

        picker.dispatchEvent(new Event('change'));
        const inspect = await vi.waitFor(() =>
            backend.expectOne({ method: 'POST', url: '/api/tools/import/inspect/' })
        );
        expect((inspect.request.body as FormData).get('file')).toBeInstanceOf(File);
        inspect.flush({ review_items: [] });

        const imported = backend.expectOne({ method: 'POST', url: '/api/tools/import/' });
        const form = imported.request.body as FormData;
        expect((form.get('file') as File).name).toBe('tools.json');
        expect(form.get('import_labels')).toBe('true');
        expect(toast.success).not.toHaveBeenCalled();
        imported.flush({});

        expect(toast.success).toHaveBeenCalledExactlyOnceWith('Tools imported successfully.');
        backend.expectOne(isGet(LABELS_URL)).flush(page([]));
        await answerTools([PARSER, REPORT, SLACK]);
        expect(tools.tools().map((tool) => tool.name)).toEqual(['Parser', 'Report', 'Slack']);
    });

    describe('more pages', () => {
        /** The sentinel's observers; `scrollIntoView` reports the sentinel in view to each. */
        let observers: { callback: IntersectionObserverCallback; targets: Element[] }[];

        beforeEach(() => {
            observers = [];
            vi.stubGlobal(
                'IntersectionObserver',
                class {
                    private readonly entry: { callback: IntersectionObserverCallback; targets: Element[] };
                    constructor(callback: IntersectionObserverCallback) {
                        this.entry = { callback, targets: [] };
                        observers.push(this.entry);
                    }
                    observe(target: Element): void {
                        this.entry.targets.push(target);
                    }
                    disconnect(): void {
                        observers.splice(observers.indexOf(this.entry), 1);
                    }
                }
            );
        });

        function scrollToEnd(): void {
            for (const { callback, targets } of [...observers]) {
                callback(
                    targets
                        // A sentinel that left the page is not scrolled to.
                        .filter((target) => target.isConnected)
                        .map((target) => ({ target, isIntersecting: true }) as IntersectionObserverEntry),
                    {} as IntersectionObserver
                );
            }
            fixture.detectChanges();
        }

        const rowNames = () => Array.from(host.querySelectorAll('.row__name')).map((name) => name.textContent?.trim());

        it('asks for the next page once the end of the list scrolls into view, and shows it after the first', async () => {
            const rows = customRows(60);
            await answerTools(rows);
            expect(rowNames()).toHaveLength(50);

            scrollToEnd();
            const [next] = await toolListRequests();
            expect(offsetOf(next.request)).toBe(50);
            next.flush(toolListPage(rows.slice(50), { count: 60 }));
            fixture.detectChanges();

            expect(rowNames()).toEqual(rows.map((row) => row.name));
        });

        const sentinel = () => host.querySelector('.tools-section__sentinel');

        it('hides the end of the list while the list reloads, and its end loads the next page after', async () => {
            const rows = customRows(60);
            await answerTools(rows);
            expect(sentinel()).not.toBeNull();

            tools.reload();
            fixture.detectChanges();
            expect(sentinel()).toBeNull();
            await answerTools(rows);
            expect(sentinel()).not.toBeNull();

            scrollToEnd();
            const [next] = await toolListRequests();
            expect(offsetOf(next.request)).toBe(50);
        });

        it('offers to retry a next page that failed, and Retry asks for that page again', async () => {
            await answerTools(customRows(60));
            scrollToEnd();
            (await toolListRequests())[0].flush(null, { status: 500, statusText: 'Server Error' });
            fixture.detectChanges();

            const retry = host.querySelector<HTMLElement>('app-fetch-error-state app-button')!;
            expect(retry).not.toBeNull();
            retry.click();

            const [again] = await toolListRequests();
            expect(offsetOf(again.request)).toBe(50);
        });
    });
});
