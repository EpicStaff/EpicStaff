import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GetMcpToolRequest, GetPythonCodeToolRequest } from '@shared/models';

import { ConfigService } from '../../../../../../../services/config';
import { ToastService } from '../../../../../../../services/notifications';
import { CustomToolsPort } from '../../../../../../tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from '../../../../../../tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { BranchTreeNode } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../../../../services/explorer-tool-actions.service';
import { ExplorerToolsStore } from '../../../../../services/explorer-tools-store.service';
import { SurfaceCatalogsStore } from '../../../../../services/surface-catalogs-store.service';
import { ToolsSectionComponent } from './tools-section.component';

const PYTHON_URL = '/api/python-code-tool/';
const MCP_URL = '/api/mcp-tools/';
const LABELS_URL = '/api/tool-labels/';
const PYTHON_EXPORT_URL = `${PYTHON_URL}export-jobs/`;
const MCP_EXPORT_URL = `${MCP_URL}export-jobs/`;
const MIXED_EXPORT_URL = '/api/tools/export-jobs/';
const EXPORT_URLS = [PYTHON_EXPORT_URL, MCP_EXPORT_URL, MIXED_EXPORT_URL];

function pythonTool(id: number, name: string, builtIn = false): GetPythonCodeToolRequest {
    return {
        id,
        name,
        description: '',
        built_in: builtIn,
        labels: [],
    } as Partial<GetPythonCodeToolRequest> as GetPythonCodeToolRequest;
}

const PARSER = pythonTool(1, 'Parser');
const REPORT = pythonTool(3, 'Report');
const WEB_SEARCH = pythonTool(2, 'Web search', true);
/** Shares its id with the Python tool "Parser". */
const SLACK = { id: 1, name: 'Slack', labels: [] } as Partial<GetMcpToolRequest> as GetMcpToolRequest;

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

    /** The server answers the tool lists, requested by the first load or a reload. */
    async function answerTools(python: GetPythonCodeToolRequest[], mcp: GetMcpToolRequest[]): Promise<void> {
        fixture.detectChanges();
        (await vi.waitFor(() => backend.expectOne(isGet(PYTHON_URL)))).flush(page(python));
        backend.expectOne(isGet(MCP_URL)).flush(page(mcp));
        backend.match(isGet(LABELS_URL)).forEach((request) => request.flush(page([])));
        await vi.waitFor(() => {
            fixture.detectChanges();
            expect(tools.tools()).toHaveLength(python.length + mcp.length);
        });
    }

    async function startExportMode(): Promise<void> {
        await answerTools([PARSER, WEB_SEARCH, REPORT], [SLACK]);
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

    function search(query: string): void {
        pageStore.search.set(query);
        fixture.detectChanges();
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
            await startExportMode();
            clickTool('Report');
            // Shows the built-in "Web search" and "Slack".
            search('c');

            clickBar(/^Select all$/);
            search('');
            expect(tools.toolsToExport().map((tool) => tool.name)).toEqual(['Report', 'Slack']);

            search('c');
            clickBar(/^Deselect all$/);
            expect(tools.toolsToExport()).toEqual([]);
        });

        it('leaves a ticked tool that no longer exists out of the count', async () => {
            await startExportMode();
            clickTool('Report');
            clickTool('Slack');
            expect(barButton(/^Export/).textContent).toContain('2');

            tools.reload();
            await answerTools([PARSER, WEB_SEARCH], [SLACK]);

            expect(barButton(/^Export/).textContent).toContain('1');
        });

        it.each([
            { python: [WEB_SEARCH], mcp: [], exportable: false },
            { python: [WEB_SEARCH, PARSER], mcp: [], exportable: true },
            { python: [WEB_SEARCH], mcp: [SLACK], exportable: true },
        ])('has tools to export: $exportable', async ({ python, mcp, exportable }) => {
            await answerTools(python, mcp);

            expect(tools.hasExportableTools()).toBe(exportable);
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
                    await answerTools([PARSER, WEB_SEARCH], [SLACK]);
                    expect(ticked()).toEqual(['Select Slack']);
                } else {
                    await new Promise((resolve) => setTimeout(resolve));
                    backend.expectNone(isGet(PYTHON_URL));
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
        await answerTools([PARSER], []);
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
        await answerTools([PARSER], []);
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
        await answerTools([PARSER, REPORT], [SLACK]);
    });
});
