import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { SidebarSlideComponent } from '@shared/components';
import { ActionCode, GetMcpToolRequest, GetPythonCodeToolRequest, ResourceCode } from '@shared/models';
import { ExportOptionsDialogService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { AgentDefinition } from '../../models/agent-definition.model';
import { Surface } from '../../models/surface.model';
import { AgentDefinitionsApiService } from '../../services/agent-definitions-api.service';
import { AgentLabelsApiService, SurfaceLabelsApiService } from '../../services/agent-labels-api.service';
import { ExplorerToolsStore } from '../../services/explorer-tools-store.service';
import { isToolListRequest, toolListPage, toolRow } from '../../services/explorer-tools-store.testing';
import { SurfacesApiService } from '../../services/surfaces-api.service';
import { AgentDefinitionsPageComponent } from './agent-definitions-page.component';
import { DetailHeaderComponent } from './components/detail-header/detail-header.component';
import { DetailMenuComponent } from './components/detail-menu/detail-menu.component';
import { ExplorerComponent } from './components/explorer/explorer.component';

const PYTHON_URL = '/api/python-code-tool/';
const MCP_URL = '/api/mcp-tools/';
const AGENT_EXPORT_URL = '/api/agent-definitions/export-jobs/';

const agent = (id: number, name: string) =>
    ({
        id,
        name,
        instruction_list: [],
        default_surfaces: [],
        labels: [],
    }) as Partial<AgentDefinition> as AgentDefinition;
const READER = agent(3, 'CV Reader');
const OTHER_AGENT = agent(4, 'Invoice Reader');
const READER_INBOX = { id: 20, name: 'Inbox', labels: [], owner_agent: READER.id } as Partial<Surface> as Surface;

const sharedSurface = (id: number, name: string, createdBy: string) =>
    ({
        id,
        name,
        labels: [],
        owner_agent: null,
        created_by: { id, display_name: createdBy, avatar_url: null },
        created_at: '2026-03-12T13:28:23Z',
        last_edited_by: null,
        last_edited_at: null,
    }) as Partial<Surface> as Surface;

const pythonTool = (tool: Partial<GetPythonCodeToolRequest>) =>
    ({ description: '', built_in: false, labels: [], ...tool }) as GetPythonCodeToolRequest;
const PARSER = pythonTool({ id: 1, name: 'Parser' });
const WEB_SEARCH = pythonTool({ id: 2, name: 'Web search', built_in: true });
const SECRET_READER = pythonTool({
    id: 5,
    name: 'Secret reader',
    python_code: { secrets: [{ id: 7, name: 'token' }] } as unknown as GetPythonCodeToolRequest['python_code'],
});
const SLACK = { id: 1, name: 'Slack', labels: [] } as Partial<GetMcpToolRequest> as GetMcpToolRequest;
/** Why the server says this user may not copy "Secret reader" (a secret its code reads lacks Use). */
const SECRET_READER_COPY_BLOCKED = 'A reason only the server writes.';

type Can = (resource: ResourceCode, action: ActionCode) => boolean;
const everything: Can = () => true;
const readOnly: Can = (_resource, action) => action === ActionCode.Read;
const allBut =
    (deniedResource: ResourceCode, deniedAction: ActionCode): Can =>
    (resource, action) =>
        resource !== deniedResource || action !== deniedAction;

// jsdom has no ResizeObserver; the tooltips and buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

// The same item offers and does the same from its explorer row and from the top of its open page.
describe('AgentDefinitionsPageComponent ⋮ of an agent or a tool', () => {
    let fixture: ComponentFixture<AgentDefinitionsPageComponent>;
    let host: HTMLElement;
    let backend: HttpTestingController;

    beforeEach(() => {
        localStorage.clear();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    /** The page with the real explorer, stores and menus over a fake backend; the editor panes stay unrendered. */
    async function render(can: Can, surfaces: Surface[] = []): Promise<void> {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                {
                    provide: PermissionsService,
                    useValue: {
                        active: signal(null),
                        can,
                        canAny: (resource: ResourceCode, actions: ActionCode[]) =>
                            actions.some((action) => can(resource, action)),
                    },
                },
                { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } },
                {
                    provide: Router,
                    useValue: { navigate: () => Promise.resolve(true), lastSuccessfulNavigation: () => null },
                },
                {
                    provide: AgentDefinitionsApiService,
                    useValue: { getAgentDefinitions: () => of([READER, OTHER_AGENT]) },
                },
                { provide: SurfacesApiService, useValue: { getSurfaces: () => of(surfaces) } },
                { provide: AgentLabelsApiService, useValue: { getLabels: () => of([]) } },
                { provide: SurfaceLabelsApiService, useValue: { getLabels: () => of([]) } },
                {
                    provide: ExportOptionsDialogService,
                    useValue: { ask: () => of({ includeKnowledge: false }) },
                },
            ],
        });
        TestBed.overrideComponent(AgentDefinitionsPageComponent, {
            set: {
                imports: [ExplorerComponent, SidebarSlideComponent, DetailHeaderComponent, DetailMenuComponent],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        backend = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AgentDefinitionsPageComponent);
        host = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        const page = <T>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
        (await vi.waitFor(() => backend.expectOne(isToolListRequest))).flush(
            toolListPage([
                toolRow('custom', PARSER.id, PARSER.name),
                toolRow('custom', WEB_SEARCH.id, WEB_SEARCH.name, { built_in: true }),
                toolRow('custom', SECRET_READER.id, SECRET_READER.name, {
                    uses_secrets: true,
                    copy_blocked_reason: SECRET_READER_COPY_BLOCKED,
                }),
                toolRow('mcp', SLACK.id, SLACK.name),
            ])
        );
        backend
            .match((request) => request.method === 'GET' && request.url === '/api/tool-labels/')
            .forEach((request) => request.flush(page([])));
        await vi.waitFor(() => {
            fixture.detectChanges();
            expect(row(PARSER.name)).toBeDefined();
        });
    }

    function row(name: string): HTMLElement | undefined {
        return Array.from(host.querySelectorAll<HTMLElement>('app-tree-node .row')).find(
            (candidate) => candidate.querySelector('.row__name')?.textContent?.trim() === name
        );
    }

    const PLACES = ['row', 'open page'] as const;

    /** Opens the tool's page; the server answers the fetch of the whole tool. */
    async function openPage(name: string): Promise<void> {
        row(name)!.querySelector<HTMLElement>('.row__name')!.click();
        fixture.detectChanges();
        const tool = [PARSER, WEB_SEARCH, SECRET_READER, SLACK].find((candidate) => candidate.name === name);
        if (tool) {
            const url = `${tool === SLACK ? MCP_URL : PYTHON_URL}${tool.id}/`;
            (await vi.waitFor(() => backend.expectOne({ method: 'GET', url }))).flush(tool);
        }
        await vi.waitFor(() => {
            fixture.detectChanges();
            expect(host.querySelector('.body__detail button[aria-label="More actions"]')).not.toBeNull();
        });
    }

    async function openMenu(place: (typeof PLACES)[number], name: string): Promise<void> {
        if (place === 'open page') await openPage(name);
        const scope = place === 'row' ? row(name)! : host.querySelector('.body__detail')!;
        scope.querySelector<HTMLButtonElement>('button[aria-label="More actions"]')!.click();
        fixture.detectChanges();
    }

    const menuItems = () => Array.from(host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
    const menuLabels = () => menuItems().map((item) => item.textContent?.trim());

    function pick(label: string): void {
        menuItems()
            .find((item) => item.textContent?.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    function refuse(request: TestRequest): void {
        request.flush(null, { status: 403, statusText: 'Forbidden' });
    }

    describe.each(PLACES)('on the %s', (place) => {
        it.each<{ item: string; user: string; can: Can; surfaces?: Surface[]; offered: string[] }>([
            {
                item: PARSER.name,
                user: 'who may do everything',
                can: everything,
                offered: ['Duplicate', 'View details', 'Show used places', 'Export', 'Delete'],
            },
            {
                item: SLACK.name,
                user: 'who may do everything',
                can: everything,
                offered: ['Duplicate', 'View details', 'Show used places', 'Export', 'Delete'],
            },
            {
                item: WEB_SEARCH.name,
                user: 'who may do everything',
                can: everything,
                offered: ['Create editable copy', 'Show used places', 'Export'],
            },
            {
                item: PARSER.name,
                user: 'who can only read',
                can: readOnly,
                offered: ['View details', 'Show used places'],
            },
            { item: WEB_SEARCH.name, user: 'who can only read', can: readOnly, offered: ['Show used places'] },
            {
                item: READER.name,
                user: 'who may do everything',
                can: everything,
                surfaces: [READER_INBOX],
                offered: ['Duplicate', 'View details', 'Export', 'Delete'],
            },
            { item: READER.name, user: 'who can only read', can: readOnly, offered: ['View details'] },
            {
                item: READER.name,
                user: 'who cannot export agents',
                can: allBut(ResourceCode.Agents, ActionCode.Export),
                offered: ['Duplicate', 'View details', 'Delete'],
            },
            {
                item: READER.name,
                user: 'who cannot create surfaces, the agent owning one that a copy would clone',
                can: allBut(ResourceCode.Surfaces, ActionCode.Create),
                surfaces: [READER_INBOX],
                offered: ['View details', 'Export', 'Delete'],
            },
        ])('"$item" offers $offered to a user $user', async ({ item, can, surfaces, offered }) => {
            await render(can, surfaces);

            await openMenu(place, item);

            expect(menuLabels()).toEqual(offered);
        });

        it('a copy this user may not make says why and does nothing', async () => {
            // The row's reason decides, not the role: this role holds Secrets: Use.
            await render(everything);
            await openMenu(place, SECRET_READER.name);
            const duplicate = fixture.debugElement
                .queryAll(By.css('[role="menuitem"]'))
                .find((item) => (item.nativeElement as HTMLElement).textContent?.trim() === 'Duplicate')!;

            expect((duplicate.nativeElement as HTMLElement).getAttribute('aria-disabled')).toBe('true');
            expect(duplicate.injector.get(MatTooltip).message).toBe(SECRET_READER_COPY_BLOCKED);

            pick('Duplicate');

            backend.expectNone(`${PYTHON_URL}${SECRET_READER.id}/copy/`);
            // The menu stays open, so the reason can still be read.
            expect(menuLabels()).toContain('Duplicate');
        });

        it('Export exports that one agent', async () => {
            await render(everything);
            await openMenu(place, READER.name);

            pick('Export');

            const start = backend.expectOne({ method: 'POST', url: AGENT_EXPORT_URL });
            expect(start.request.body).toEqual({ ids: [READER.id], include_knowledge: false });
            // Refused, so no job is polled after the test.
            refuse(start);
        });

        it('Show used places opens the usage of that tool', async () => {
            await render(everything);
            await openMenu(place, PARSER.name);

            pick('Show used places');
            backend.expectOne(`${PYTHON_URL}${PARSER.id}/usage-detail/`).flush({
                agent_surface: [{ id: 8, name: 'Screening surface' }],
                shared_surface: [],
                inline_surface: [],
            });
            TestBed.tick();

            expect(document.querySelector('app-tool-usage-dialog')?.textContent).toContain('Screening surface');
        });
    });

    // The list rows carry no owner: the tool is fetched by id for it.
    it('View details on a tool row shows the owner of the tool the server returns by id', async () => {
        await render(everything);
        await openMenu('row', SLACK.name);

        pick('View details');
        (await vi.waitFor(() => backend.expectOne({ method: 'GET', url: `${MCP_URL}${SLACK.id}/` }))).flush({
            ...SLACK,
            created_by: { id: 9, display_name: 'Olena Petrenko', avatar_url: null },
            created_at: '2026-03-12T13:28:23Z',
            last_edited_by: null,
            last_edited_at: null,
        });
        TestBed.tick();

        expect(document.querySelector('app-authorship-details-dialog')?.textContent).toContain('Olena Petrenko');
    });

    it('Duplicate on an open tool with unsaved edits copies it only once they are saved', async () => {
        await render(everything);
        await openMenu('open page', PARSER.name);
        const saved = new Subject<boolean>();
        const copyUrl = `${PYTHON_URL}${PARSER.id}/copy/`;
        fixture.debugElement.injector
            .get(ExplorerToolsStore)
            .registerEditor({ flush: () => saved, hold: () => undefined, hasUnsavedEdits: () => true });

        pick('Duplicate');
        backend.expectNone(copyUrl);
        saved.next(true);

        refuse(backend.expectOne({ method: 'POST', url: copyUrl }));
    });

    it('View details on a shared surface row opens its details at once, leaving the open tool and its edits alone', async () => {
        await render(everything, [
            sharedSurface(30, 'CRM access', 'Ivan Bohun'),
            sharedSurface(31, 'HR access', 'Olena Petrenko'),
        ]);
        await openPage(PARSER.name);
        // A save that never ends: anything that waits for the open tool's edits would not happen.
        fixture.debugElement.injector.get(ExplorerToolsStore).registerEditor({
            flush: () => new Subject<boolean>(),
            hold: () => undefined,
            hasUnsavedEdits: () => true,
        });

        await openMenu('row', 'HR access');
        expect(menuLabels()).toEqual(['Duplicate', 'View details', 'Delete']);
        pick('View details');
        TestBed.tick();

        const details = document.querySelector('app-authorship-details-dialog')?.textContent;
        expect(details).toContain('Surface Details');
        expect(details).toContain('Olena Petrenko');
        expect(host.querySelector('app-custom-tool-pane')).not.toBeNull();
    });
});
