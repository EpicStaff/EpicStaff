import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { ConfirmationDialogService, JsonEditorComponent, SelectComponent } from '@shared/components';
import {
    ActionCode,
    ActivePermissions,
    GetMcpToolRequest,
    GetPythonCodeToolRequest,
    ResourceCode,
} from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { of } from 'rxjs';

import { GuidedTourService } from '../../../../core/guided-tour';
import { preflightPermissionInterceptor } from '../../../../core/interceptors/preflight-permission.interceptor';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { provideLoadedExecutionTimeoutLimits } from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { NodeSecretsFieldComponent } from '../../../../visual-programming/components/node-secrets-field/node-secrets-field.component';
import { AgentsPageStore } from '../../services/agents-page-store.service';
import { ExplorerToolsStore } from '../../services/explorer-tools-store.service';
import {
    isToolListRequest,
    offsetOf,
    queryOf,
    toolListPage,
    toolRow,
} from '../../services/explorer-tools-store.testing';
import { AgentDefinitionsPageComponent } from './agent-definitions-page.component';
import { CustomToolPaneComponent } from './components/tool-detail/custom-tool-pane.component';

const PYTHON_URL = '/api/python-code-tool/';
const MCP_URL = '/api/mcp-tools/';
const TOOL_LABELS_URL = '/api/tool-labels/';
/** A tool fetched by id: its list URL and the id. */
const TOOL_DETAIL = /^(\/api\/(?:python-code-tool|mcp-tools)\/)(\d+)\/$/;
/** The Tools section waits this long after a search or filter change before asking the server. */
const QUERY_DEBOUNCE_MS = 250;
/** Longer than the name check's pause (500 ms), the labels' (300 ms) and the pause before an autosave (500 ms). */
const AFTER_PAUSES_MS = 600;

const variable = (name: string) => ({
    name,
    type: 'string',
    description: `The ${name}`,
    input_type: 'agent_input',
    required: true,
    default_value: null,
});

function pythonTool(id: number, name: string): GetPythonCodeToolRequest {
    return {
        id,
        name,
        description: 'Stored text',
        built_in: false,
        labels: [],
        built_in_labels: [],
        variables: [variable('city'), variable('country')],
        python_code: {
            id: id * 10,
            code: 'def main(city, country):\n    return city\n',
            entrypoint: 'main',
            secrets: [],
            execution_timeout: 300,
        },
    } as unknown as GetPythonCodeToolRequest;
}

const PARSER = pythonTool(1, 'Parser');
const REPORT = pythonTool(3, 'Report');
/** Shares its id with the Python tool "Parser". */
const SLACK = {
    id: 1,
    name: 'Slack',
    transport: 'https://mcp.example.com/sse',
    tool_name: 'Stored text',
    timeout: 30,
    init_timeout: 10,
    auth_secret_id: null,
    labels: [],
} as Partial<GetMcpToolRequest> as GetMcpToolRequest;

/** The same edits in the two editor panes; `text` is a required text field saved on blur as `field`. */
const PANES = [
    {
        pane: 'a Python tool',
        tool: PARSER,
        url: PYTHON_URL,
        name: '#custom-tool-name',
        text: '#custom-tool-description',
        field: 'description',
        addItem: 'Python',
        fillDraft: (): void => type('#custom-tool-description', 'Reads mail'),
    },
    {
        pane: 'an MCP tool',
        tool: SLACK,
        url: MCP_URL,
        name: '#mcp-tool-name',
        text: '#mcp-tool-tool-name',
        field: 'tool_name',
        addItem: 'MCP',
        fillDraft: (): void => {
            type('#mcp-tool-tool-name', 'read_mail');
            type('#mcp-tool-transport', 'https://mcp.example.com/mail');
        },
    },
] as const;

type Grants = (resource: ResourceCode, action: ActionCode) => boolean;
const EVERYTHING: Grants = () => true;

// jsdom has no ResizeObserver; the tooltips and buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const page = <T>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const SERVER_ERROR = { status: 500, statusText: 'Server Error' };
const NOT_FOUND = { status: 404, statusText: 'Not Found' };

let fixture: ComponentFixture<AgentDefinitionsPageComponent>;
let host: HTMLElement;
let backend: HttpTestingController;
/** Every "are you sure" shown; each is answered with `confirmAnswer`. */
let confirm: ReturnType<typeof vi.fn>;
let confirmAnswer: boolean;
/** What the server holds now; a test that saves something updates it. */
let stored: { python: GetPythonCodeToolRequest[]; mcp: GetMcpToolRequest[] };
/** The URLs of the list requests answered so far. */
let loadedUrls: string[];
let filePicker: ReturnType<typeof vi.spyOn>;

async function settle(ms = 0): Promise<void> {
    fixture.detectChanges();
    await vi.advanceTimersByTimeAsync(ms);
    fixture.detectChanges();
}

/** The GET requests waiting for an answer (of those `which` picks), without the name checks. */
const openLoads = (which: (load: TestRequest) => boolean = () => true): TestRequest[] =>
    backend
        .match(
            (request) => request.method === 'GET' && !request.params.has('name') && which({ request } as TestRequest)
        )
        .filter((request) => !request.cancelled);

/** The server's tool list: the stored tools whose name has the search, Python first, one page of them. */
function answerToolList(load: TestRequest): void {
    const query = queryOf(load.request);
    const search = (query.get('search') ?? '').toLowerCase();
    const rows = [
        ...stored.python.map((tool) =>
            toolRow('custom', tool.id, tool.name, {
                description: tool.description,
                built_in: tool.built_in,
                labels: tool.labels,
            })
        ),
        ...stored.mcp.map((tool) => toolRow('mcp', tool.id, tool.name, { labels: tool.labels })),
    ].filter((row) => row.name.toLowerCase().includes(search));
    const offset = offsetOf(load.request);
    const end = offset + Number(query.get('limit'));
    load.flush(toolListPage(rows.slice(offset, end), { count: rows.length, next: end < rows.length ? 'more' : null }));
}

function answerLoad(load: TestRequest): void {
    const { url } = load.request;
    loadedUrls.push(url);
    const detail = TOOL_DETAIL.exec(url);
    if (isToolListRequest(load.request)) answerToolList(load);
    else if (detail) {
        const tools: { id: number }[] = detail[1] === MCP_URL ? stored.mcp : stored.python;
        const tool = tools.find((candidate) => candidate.id === Number(detail[2]));
        if (tool) load.flush(tool);
        else load.flush(null, NOT_FOUND);
    } else if (url === TOOL_LABELS_URL) {
        load.flush(page([{ id: 5, name: 'Mail', parent: null, full_path: 'Mail', metadata: {} }]));
    } else load.flush({ ...page([]), result: [] });
}

async function answerLoads(which?: (load: TestRequest) => boolean): Promise<void> {
    openLoads(which).forEach(answerLoad);
    await settle();
}

function failLoads(): void {
    for (const load of openLoads()) if (!load.cancelled) load.flush(null, SERVER_ERROR);
}

/** The page with the real explorer, stores, services and tool panes over a fake backend; Monaco stays out. */
async function open(grants: Grants = EVERYTHING, queryParams: Record<string, string> = {}): Promise<void> {
    confirm = vi.fn(() => of(confirmAnswer));
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(withInterceptors([preflightPermissionInterceptor])),
            provideHttpClientTesting(),
            provideLoadedExecutionTimeoutLimits(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap(queryParams) } } },
            {
                provide: Router,
                useValue: { navigate: () => Promise.resolve(true), lastSuccessfulNavigation: () => null },
            },
            { provide: GuidedTourService, useValue: { activeTour: signal(null) } },
            { provide: ConfirmationDialogService, useValue: { confirm, confirmMoveToRecycleBin: confirm } },
            {
                provide: SecretsStorageService,
                useValue: {
                    secrets: signal([]),
                    getSecrets: () => of([]),
                    selectItems: () => [],
                    namesForIds: () => [],
                    isBinned: () => false,
                },
            },
        ],
    });
    // Monaco does not run in jsdom, and the secrets field has its own spec: both stay unrendered custom elements.
    TestBed.overrideComponent(CustomToolPaneComponent, {
        remove: { imports: [CodeEditorComponent, JsonEditorComponent, NodeSecretsFieldComponent] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    TestBed.inject(PermissionsService).setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: { id: 1, name: 'Custom' },
        permissions: Object.fromEntries(
            Object.values(ResourceCode).map((resource) => [
                resource,
                Object.values(ActionCode).filter((action) => grants(resource, action)),
            ])
        ) as ActivePermissions['permissions'],
    });
    backend = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AgentDefinitionsPageComponent);
    host = fixture.nativeElement as HTMLElement;
    await settle();
}

async function openLoaded(grants?: Grants, queryParams?: Record<string, string>): Promise<void> {
    await open(grants, queryParams);
    await answerLoads();
    // The Tools section asks for its list once the agents have loaded; a tool opened from a link is then fetched.
    await answerLoads();
    await answerLoads();
}

const storeOf = () => fixture.debugElement.injector.get(ExplorerToolsStore);
const rowNames = () =>
    Array.from(host.querySelectorAll('app-tools-section .row__name')).map((name) => name.textContent?.trim());

async function clickRow(name: string, modifiers: MouseEventInit = {}): Promise<void> {
    Array.from(host.querySelectorAll<HTMLElement>('app-tools-section .row__name'))
        .find((row) => row.textContent?.trim() === name)!
        .dispatchEvent(new MouseEvent('click', { bubbles: true, ...modifiers }));
    await settle();
    // The tool opened by the click, then what its pane loads for its pickers; a list reload stays unanswered.
    const notTheList = (load: TestRequest) => !isToolListRequest(load.request);
    await answerLoads(notTheList);
    await answerLoads(notTheList);
}

function field(selector: string): HTMLInputElement {
    return host.querySelector<HTMLInputElement>(selector)!;
}

/** Types into a field and stays in it. */
function type(selector: string, text: string): void {
    const input = field(selector);
    input.focus();
    input.value = text;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

/** Types into a field and leaves it, which is when text fields save. */
async function edit(selector: string, text: string): Promise<void> {
    type(selector, text);
    field(selector).blur();
    await settle();
}

const saveStatus = () => host.querySelector('app-tool-save-status')!.textContent!.trim();
const expectSave = (url: string, id: number) => backend.expectOne({ method: 'PUT', url: `${url}${id}/` });
const expectNothingSent = () => backend.expectNone((request) => ['PUT', 'POST', 'PATCH'].includes(request.method));

/** The server stores the tool as sent and answers the save with it. */
async function accept(save: TestRequest, tool: object): Promise<void> {
    const saved = { ...tool, ...save.request.body };
    const list = save.request.url.startsWith(MCP_URL) ? 'mcp' : 'python';
    stored = { ...stored, [list]: [...stored[list].filter((each) => each.id !== saved.id), saved] };
    save.flush(saved);
    await settle();
}

/** Leaves the route; the result is the guard's answer, undefined while it waits. */
function leave(): () => boolean | undefined {
    let went: boolean | undefined;
    const answer = fixture.componentInstance.canDeactivate();
    if (typeof answer === 'boolean') went = answer;
    else answer.subscribe((value) => (went = value));
    return () => went;
}

function warnsOnTabClose(): boolean {
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
}

async function openSectionMenu(section: string, button: 'Add' | 'More'): Promise<void> {
    host.querySelector<HTMLElement>(`[data-section-id="${section}"] .header__action[aria-label="${button}"]`)!.click();
    await settle();
}

async function pick(label: string): Promise<void> {
    Array.from(host.querySelectorAll<HTMLElement>('[role="menuitem"]'))
        .find((item) => item.textContent?.trim().startsWith(label))!
        .click();
    await settle();
}

async function answerNameCheck(url: string, taken: boolean): Promise<void> {
    await settle(AFTER_PAUSES_MS);
    const check = backend.expectOne((request) => request.url === url && request.params.has('name'));
    const name = check.request.params.get('name');
    check.flush(page(taken ? [{ id: 99, name }] : []));
    await settle();
}

const sectionIds = (selector: string) =>
    Array.from(host.querySelectorAll<HTMLElement>(selector)).map((section) => section.dataset['sectionId']);

/** Opens the Tools section, collapsed at first for whoever may read agents. */
async function openTools(): Promise<void> {
    const toggle = host.querySelector<HTMLElement>('[data-section-id="tools"] .header__toggle')!;
    if (toggle.getAttribute('aria-expanded') === 'false') toggle.click();
    await settle();
}

/** The page with "Parser" and "Report" picked with Ctrl + click and no tool open. */
async function openPicked(): Promise<void> {
    await openLoaded();
    await openTools();
    await clickRow(PARSER.name, { ctrlKey: true });
    await clickRow(REPORT.name, { ctrlKey: true });
}

/** Types in the explorer search; the Tools section asks the server once the typing pauses. */
async function searchFor(query: string): Promise<void> {
    const box = host.querySelector<HTMLInputElement>('app-tree-search input')!;
    box.value = query;
    box.dispatchEvent(new Event('input'));
    await settle(QUERY_DEBOUNCE_MS);
    await answerLoads();
}

const unused = (ids: number[]) =>
    ids.map((id) => ({
        id,
        agent_surface_count: 0,
        shared_surface_count: 0,
        inline_surface_count: 0,
        is_built_in: false,
    }));

async function answerUsage(url: string): Promise<number[]> {
    const usage = backend.expectOne({ method: 'POST', url: `${url}usage/` });
    const ids = usage.request.body.ids as number[];
    usage.flush(unused(ids));
    await settle();
    return ids;
}

describe('AgentDefinitionsPageComponent tools', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // jsdom lacks it.
        Element.prototype.scrollTo = () => undefined;
        localStorage.clear();
        localStorage.setItem('tools:parametersTableMode', 'true');
        stored = { python: [PARSER, REPORT], mcp: [SLACK] };
        confirmAnswer = false;
        loadedUrls = [];
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
    });
    afterEach(() => {
        fixture.destroy();
        vi.useRealTimers();
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        Reflect.deleteProperty(Element.prototype, 'scrollTo');
        localStorage.clear();
    });

    describe.each(PANES)('with $pane open', ({ tool, url, name, text, field: savedField, addItem, fillDraft }) => {
        async function openTool(): Promise<void> {
            await openLoaded();
            await openTools();
            await clickRow(tool.name);
        }

        it('sends an edit made while a save runs once that save has ended', async () => {
            await openTool();
            await edit(text, 'First');
            const first = expectSave(url, tool.id);

            await edit(text, 'Second');
            expectNothingSent();
            await accept(first, tool);

            const second = expectSave(url, tool.id);
            expect([first.request.body[savedField], second.request.body[savedField]]).toEqual(['First', 'Second']);
            await accept(second, tool);
            expect(saveStatus()).toBe('Saved');
        });

        it('leaves the page only once the edit is saved', async () => {
            await openTool();
            type(text, 'Typed');

            const left = leave();
            await settle();
            const save = expectSave(url, tool.id);
            expect(save.request.body[savedField]).toBe('Typed');
            expect(left()).toBeUndefined();

            await accept(save, tool);
            expect(left()).toBe(true);
            expect(confirm).not.toHaveBeenCalled();
        });

        it.each([
            { answer: 'leave', confirmed: true },
            { answer: 'stay', confirmed: false },
        ])('asks before leaving with an edit the server refused; the user picks $answer', async ({ confirmed }) => {
            confirmAnswer = confirmed;
            await openTool();
            type(text, 'Typed');

            const left = leave();
            await settle();
            expectSave(url, tool.id).flush(null, SERVER_ERROR);
            await settle();

            expect(confirm).toHaveBeenCalledOnce();
            expect(left()).toBe(confirmed);
        });

        it('warns on closing the tab while an edit is not stored yet', async () => {
            await openTool();
            expect(warnsOnTabClose()).toBe(false);

            type(text, 'Typed');
            expect(warnsOnTabClose()).toBe(true);

            field(text).blur();
            await settle();
            const save = expectSave(url, tool.id);
            expect(warnsOnTabClose()).toBe(true);

            await accept(save, tool);
            expect(warnsOnTabClose()).toBe(false);
        });

        it('lets an untouched draft go without a warning', async () => {
            await openLoaded();
            await openTools();
            await openSectionMenu('tools', 'Add');
            await pick(addItem);
            expect(field(name)).not.toBeNull();

            expect(warnsOnTabClose()).toBe(false);
            expect(leave()()).toBe(true);
        });

        it('saves a rename whose name check still runs when the user leaves', async () => {
            await openTool();
            type(name, 'Renamed');

            const left = leave();
            await answerNameCheck(url, false);
            const save = expectSave(url, tool.id);
            expect(save.request.body.name).toBe('Renamed');
            expect(left()).toBeUndefined();

            await accept(save, tool);
            expect(left()).toBe(true);
            expect(confirm).not.toHaveBeenCalled();
        });

        it('asks before leaving with a name that turns out to be taken', async () => {
            await openTool();
            type(name, 'Taken');

            const left = leave();
            await answerNameCheck(url, true);

            expectNothingSent();
            expect(confirm).toHaveBeenCalledOnce();
            expect(left()).toBe(false);
        });

        it('creates a complete draft whose name check still runs when the user leaves', async () => {
            await openLoaded();
            await openTools();
            await openSectionMenu('tools', 'Add');
            await pick(addItem);
            fillDraft();
            type(name, 'Mail reader');

            const left = leave();
            await answerNameCheck(url, false);
            const create = backend.expectOne({ method: 'POST', url });
            expect(create.request.body.name).toBe('Mail reader');
            await accept(create, { ...tool, id: 40 });

            expect(left()).toBe(true);
            expect(confirm).not.toHaveBeenCalled();
        });

        it('shows the saved version when reopened before the list has reloaded', async () => {
            await openTool();
            await edit(text, 'Edited');
            await accept(expectSave(url, tool.id), tool);

            await clickRow(REPORT.name);
            await clickRow(tool.name);

            expect(field(name).value).toBe(tool.name);
            expect(field(text).value).toBe('Edited');
        });

        it('clears "Not saved" once the edit that could not be saved is undone', async () => {
            await openTool();
            await edit(text, '');
            expect(saveStatus()).toBe('Not saved');

            await edit(text, 'Stored text');

            expect(saveStatus()).toBe('');
            expectNothingSent();
        });

        it.each([
            { user: 'without Update', denied: ActionCode.Update, draft: false },
            { user: 'without Create, on a draft,', denied: ActionCode.Create, draft: true },
        ])('lets a user $user edit no field and sends nothing', async ({ denied, draft }) => {
            await openLoaded((resource, action) => resource !== ResourceCode.Tools || action !== denied);
            await openTools();
            if (draft) {
                storeOf().beginCreateTool(url === MCP_URL ? 'mcp' : 'custom');
                await settle();
            } else await clickRow(tool.name);

            const pane = fixture.debugElement.query(By.css('.tool-pane'));
            const editable = Array.from(
                (pane.nativeElement as HTMLElement).querySelectorAll<HTMLInputElement>('input, textarea')
            ).filter(
                (control) =>
                    !control.readOnly &&
                    !control.disabled &&
                    // Switches the view of the parameters, not a field; the parameters table is checked below.
                    !control.closest('.parameters-mode-switch, app-parameters-table-view')
            );
            expect(editable.map((control) => control.id || control.getAttribute('aria-label'))).toEqual([]);
            const pickers = pane
                .queryAll(By.directive(SelectComponent))
                .filter((select) => !(select.nativeElement as HTMLElement).closest('app-parameters-table-view'));
            expect(pickers.map((select) => (select.componentInstance as SelectComponent).readonly())).toEqual([true]);
            expect(
                pane
                    .queryAll(By.css('app-parameters-table-view, app-code-editor'))
                    .map((editor) => editor.componentInstance?.readOnly?.() ?? editor.nativeElement.readOnly)
            ).toEqual(url === MCP_URL ? [] : [true, true]);
            expect(
                pane.queryAll(By.css('app-node-secrets-field')).every((secrets) => secrets.nativeElement.readOnly)
            ).toBe(true);

            (pane.nativeElement as HTMLElement).dispatchEvent(
                new KeyboardEvent('keydown', { code: 'KeyS', ctrlKey: true, bubbles: true })
            );
            await settle(AFTER_PAUSES_MS);
            expectNothingSent();
        });
    });

    it('does not save an invalid parameter while the Parameters section is collapsed', async () => {
        await openLoaded();
        await openTools();
        await clickRow(PARSER.name);
        const names = Array.from(
            host.querySelectorAll<HTMLInputElement>('app-parameters-table-view input[aria-label="Name"]')
        );
        names[1].value = 'city';
        names[1].dispatchEvent(new Event('input'));
        host.querySelector<HTMLElement>('section[aria-label="Parameters"] .section__header')!.click();

        await settle(AFTER_PAUSES_MS);
        await edit('#custom-tool-description', 'Edited');

        expectNothingSent();
        expect(saveStatus()).toBe('Not saved');
    });

    it('keeps the list and the open editor when a reload fails, and says so', async () => {
        await openLoaded();
        await openTools();
        await clickRow(PARSER.name);
        const error = vi.spyOn(TestBed.inject(ToastService), 'error');
        await edit('#custom-tool-description', 'Edited');
        await accept(expectSave(PYTHON_URL, PARSER.id), PARSER);

        failLoads();
        await settle();

        expect(rowNames()).toEqual(['Parser', 'Report', 'Slack']);
        expect(field('#custom-tool-description').value).toBe('Edited');
        expect(error).toHaveBeenCalledOnce();
    });

    it('closes the pane of an open tool that no longer exists', async () => {
        await openLoaded();
        await openTools();
        stored = { python: [REPORT], mcp: [SLACK] };

        await clickRow(PARSER.name);

        expect(host.querySelector('app-custom-tool-pane')).toBeNull();
        expect(fixture.debugElement.injector.get(AgentsPageStore).selectedNode().kind).not.toBe('tool');
    });

    it('offers to retry when the first load fails', async () => {
        await open();
        await answerLoads();
        failLoads();
        await openTools();

        expect(host.querySelector('app-tools-section app-fetch-error-state')).not.toBeNull();
        expect(rowNames()).toEqual([]);
    });

    describe("from the Tools section's ⋮", () => {
        // A search clears the picked tools: a pick hidden by it is not acted on.
        it('deletes only the tools picked among those now shown', async () => {
            confirmAnswer = true;
            await openPicked();
            await searchFor('Report');
            expect(rowNames()).toEqual(['Report']);
            await clickRow(REPORT.name, { ctrlKey: true });

            await openSectionMenu('tools', 'More');
            await pick('Delete selected');

            expect(await answerUsage(PYTHON_URL)).toEqual([REPORT.id]);
            const remove = backend.expectOne({ method: 'POST', url: `${PYTHON_URL}bulk-delete/` });
            expect(remove.request.body).toEqual({ ids: [REPORT.id] });
        });

        it('labels only the tools picked among those now shown', async () => {
            await openPicked();
            await searchFor('Report');
            await clickRow(REPORT.name, { ctrlKey: true });

            await openSectionMenu('tools', 'More');
            await pick('Labels…');
            document.querySelector<HTMLInputElement>('app-label-popover-shell .list__row input')!.click();
            await settle(AFTER_PAUSES_MS);

            const labelled = backend.match((request) => request.method === 'PATCH');
            expect(labelled.map(({ request }) => [request.url, request.body])).toEqual([
                [`${PYTHON_URL}${REPORT.id}/`, { labels: [5] }],
            ]);
        });

        it('keeps the picked tools when Escape closes the menu', async () => {
            await openPicked();
            await openSectionMenu('tools', 'More');

            document.activeElement!.dispatchEvent(
                new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
            );
            await settle();

            expect(host.querySelector('[role="menuitem"]')).toBeNull();
            expect(
                storeOf()
                    .selectedTools()
                    .map((tool) => tool.name)
            ).toEqual(['Parser', 'Report']);
        });

        it.each(['Delete selected', 'Delete all unused'])(
            '"%s" keeps the open tool when the delete of its kind failed',
            async (action) => {
                confirmAnswer = true;
                await openLoaded();
                await openTools();
                await clickRow(SLACK.name);
                await clickRow(SLACK.name, { ctrlKey: true });
                await clickRow(PARSER.name, { ctrlKey: true });
                await clickRow(REPORT.name, { ctrlKey: true });

                await openSectionMenu('tools', 'More');
                await pick(action);
                if (action === 'Delete selected') {
                    await answerUsage(PYTHON_URL);
                    // Both usages are asked for at once; the second answer is what opens the confirmation.
                    await answerUsage(MCP_URL);
                } else {
                    // The server lists the unused tools.
                    await answerLoads();
                }
                backend.expectOne({ method: 'POST', url: `${PYTHON_URL}bulk-delete/` }).flush({ deleted: 2 });
                backend.expectOne({ method: 'POST', url: `${MCP_URL}bulk-delete/` }).flush(null, SERVER_ERROR);
                stored = { python: [], mcp: [SLACK] };
                await settle();
                await answerLoads();

                expect(rowNames()).toEqual(['Slack']);
                expect(host.querySelector('app-mcp-tool-pane')).not.toBeNull();
                expect(
                    storeOf()
                        .selectedTools()
                        .map((tool) => tool.name)
                ).toEqual(['Slack']);
            }
        );

        it.each([
            { section: 'tools', item: 'Select all', done: () => storeOf().selectedTools().length === 3 },
            { section: 'tools', item: 'Export…', done: () => storeOf().exportMode() },
            { section: 'tools', item: 'Import', done: () => filePicker.mock.calls.length === 1 },
            {
                section: 'agents',
                item: 'Export…',
                done: () => fixture.debugElement.injector.get(AgentsPageStore).agentExportMode(),
            },
            { section: 'agents', item: 'Import', done: () => filePicker.mock.calls.length === 1 },
        ])('$item in $section does not ask about an edit that cannot be saved', async ({ section, item, done }) => {
            await openLoaded();
            await openTools();
            await clickRow(PARSER.name);
            await edit('#custom-tool-description', '');
            filePicker = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => undefined);

            await openSectionMenu(section, 'More');
            await pick(item);
            // "Select all" asks the server for every matching tool.
            await answerLoads();

            expect(confirm).not.toHaveBeenCalled();
            expect(done()).toBe(true);
        });
    });

    describe('opened from a link', () => {
        const toolsExpanded = () =>
            host.querySelector('[data-section-id="tools"] .header__toggle')?.getAttribute('aria-expanded');
        const openPaneName = () =>
            host.querySelector<HTMLInputElement>('#custom-tool-name, #mcp-tool-name')?.value ?? null;

        beforeEach(() => localStorage.setItem('agents-explorer/hiddenSections', JSON.stringify(['tools'])));

        it.each<{ link: string; queryParams: Record<string, string>; selected: string | null }>([
            { link: '?section=tools', queryParams: { section: 'tools' }, selected: null },
            { link: '?toolKind=custom&toolId=1', queryParams: { toolKind: 'custom', toolId: '1' }, selected: 'Parser' },
            // Slack shares its id with the Python tool Parser: the kind picks the list.
            { link: '?toolKind=mcp&toolId=1', queryParams: { toolKind: 'mcp', toolId: '1' }, selected: 'Slack' },
        ])(
            'shows and expands the Tools section the user hid, opening $selected for $link',
            async ({ queryParams, selected }) => {
                await openLoaded(EVERYTHING, queryParams);

                expect(sectionIds('.explorer__section[data-section-id]')).toContain('tools');
                expect(toolsExpanded()).toBe('true');
                expect(rowNames()).toEqual(['Parser', 'Report', 'Slack']);
                expect(openPaneName()).toBe(selected);
            }
        );
    });

    describe('for a user who may not read agents', () => {
        const readOnlyOf =
            (...resources: ResourceCode[]): Grants =>
            (resource, action) =>
                resources.includes(resource) && action === ActionCode.Read;

        it.each([
            { readable: 'tools', resources: [ResourceCode.Tools] },
            { readable: 'tools and surfaces', resources: [ResourceCode.Tools, ResourceCode.Surfaces] },
        ])(
            'shows the Tools section alone and asks for nothing of the agents, reading $readable',
            async ({ resources }) => {
                await openLoaded(readOnlyOf(...resources));

                expect(sectionIds('.explorer__section[data-section-id]')).toEqual(['tools']);
                expect(rowNames()).toEqual(['Parser', 'Report', 'Slack']);
                expect(loadedUrls.filter((url) => /agent|surface/.test(url))).toEqual([]);
            }
        );

        it('lists the Tools section alone in the Sections window, also with access to surfaces', async () => {
            await openLoaded(readOnlyOf(ResourceCode.Tools, ResourceCode.Surfaces));

            host.querySelector<HTMLElement>('.explorer__title-btn')!.click();
            await settle();

            expect(sectionIds('app-branches-filter [data-section-id]')).toEqual(['tools']);
        });
    });
});
