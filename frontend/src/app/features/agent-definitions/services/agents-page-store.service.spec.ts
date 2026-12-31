import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Provider, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ExportOptions, LabelColor, LabelDto } from '@shared/models';
import { ExportOptionsDialogService } from '@shared/services';
import { EMPTY, Observable, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { entityRefusalEnvelope } from '../../../shared/testing/error-envelope.testing';
import { storedZip } from '../../../shared/utils/read-export-envelope.testing';
import { AgentDefinition, CreateAgentDefinitionRequest } from '../models/agent-definition.model';
import { ExplorerSectionId } from '../models/explorer.model';
import { CreateSurfaceRequest, Surface, SurfaceStorageItem } from '../models/surface.model';
import { SurfaceUsage } from '../models/surface-usage.model';
import { BranchTreeNode } from '../models/tree-node.model';
import { AgentDefinitionsApiService } from './agent-definitions-api.service';
import { AgentLabelsApiService, SurfaceLabelsApiService } from './agent-labels-api.service';
import { AgentsPageStore } from './agents-page-store.service';
import { UNLABELED_FILTER_VALUE } from './label-scope';
import { SurfaceCatalogsStore } from './surface-catalogs-store.service';
import { SurfacesApiService } from './surfaces-api.service';

const SALES = 1;
const ENTERPRISE = 2;
const SUPPORT = 3;
const PLAYBOOKS = 20;

function labelDto(id: number, name: string, parent: number | null = null): LabelDto {
    return { id, name, parent, full_path: name, created_at: '', metadata: { color: LabelColor.Blue } };
}

function agent(id: number, name: string, labelIds: number[] = [], ownedSurfaceIds: number[] = []): AgentDefinition {
    return {
        id,
        name,
        labels: labelIds,
        instruction_list: [],
        default_surfaces: ownedSurfaceIds.map((surface) => ({ surface, place: 'all' as const })),
    } as Partial<AgentDefinition> as AgentDefinition;
}

function surface(id: number, name: string, labelIds: number[] = [], ownerAgentId: number | null = null): Surface {
    return { id, name, labels: labelIds, owner_agent: ownerAgentId } as Partial<Surface> as Surface;
}

const NO_USAGE: SurfaceUsage = { agents: [], flows: [] };

/** The bodies the store sent to create agents and surfaces. */
interface SentBodies {
    agents: CreateAgentDefinitionRequest[];
    surfaces: Array<Partial<Surface>>;
}

/**
 * The real store over fake HTTP edges, loaded with the given rows. Like the API, PATCH and POST answer
 * with the saved row.
 */
function loadStore(rows: {
    agents: AgentDefinition[];
    surfaces?: Surface[];
    agentLabels?: LabelDto[];
    surfaceLabels?: LabelDto[];
    getUsage?: (id: number) => Observable<SurfaceUsage>;
    sent?: SentBodies;
}): AgentsPageStore {
    const surfaces = rows.surfaces ?? [];
    TestBed.configureTestingModule({
        providers: [
            AgentsPageStore,
            {
                provide: AgentDefinitionsApiService,
                useValue: {
                    getAgentDefinitions: () => of(rows.agents),
                    partialUpdate: (id: number, body: Partial<AgentDefinition>) =>
                        of({ ...rows.agents.find((row) => row.id === id)!, ...body }),
                    create: (body: CreateAgentDefinitionRequest) => {
                        rows.sent?.agents.push(body);
                        return of(agent(99, body.name, body.labels ?? []));
                    },
                    delete: () => of(undefined),
                },
            },
            {
                provide: SurfacesApiService,
                useValue: {
                    getSurfaces: () => of(surfaces),
                    getUsage: rows.getUsage ?? (() => of(NO_USAGE)),
                    partialUpdate: (id: number, body: Partial<Surface>) =>
                        of({ ...surfaces.find((row) => row.id === id)!, ...body }),
                    create: (body: Partial<Surface>) => {
                        rows.sent?.surfaces.push(body);
                        return of({ ...surface(98, body.name ?? ''), ...body });
                    },
                    delete: () => of(undefined),
                },
            },
            { provide: AgentLabelsApiService, useValue: { getLabels: () => of(rows.agentLabels ?? []) } },
            { provide: SurfaceLabelsApiService, useValue: { getLabels: () => of(rows.surfaceLabels ?? []) } },
            { provide: PermissionsService, useValue: { can: () => true } },
            { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 7 }) } },
            { provide: ToastService, useValue: { success: () => undefined, error: () => undefined } },
            { provide: SurfaceCatalogsStore, useValue: {} },
        ],
    });
    const store = TestBed.inject(AgentsPageStore);
    store.load();
    return store;
}

const labels = (nodes: BranchTreeNode[]): string[] => nodes.map((node) => node.label);

describe('AgentsPageStore label filter', () => {
    function storeWithLabels(): AgentsPageStore {
        return loadStore({
            agents: [
                agent(1, 'Lead qualifier', [ENTERPRISE], [12]),
                agent(2, 'Tier-1 bot', [SUPPORT]),
                agent(3, 'Draft bot'),
            ],
            surfaces: [
                surface(10, 'CRM access', [PLAYBOOKS]),
                surface(11, 'Web search'),
                surface(12, 'Qualify in chat', [], 1),
            ],
            agentLabels: [
                labelDto(SALES, 'Sales'),
                labelDto(ENTERPRISE, 'Enterprise', SALES),
                labelDto(SUPPORT, 'Support'),
            ],
            surfaceLabels: [labelDto(PLAYBOOKS, 'Playbooks')],
        });
    }

    it('narrows each section by its own label tree, together with the search', () => {
        const store = storeWithLabels();

        store.agentLabels.filter.set([String(SALES)]);
        store.surfaceLabels.filter.set([String(PLAYBOOKS)]);

        expect(labels(store.agentsTree())).toEqual(['Lead qualifier']);
        expect(labels(store.surfacesTree())).toEqual(['CRM access']);

        store.setSearch('tier');
        expect(labels(store.agentsTree())).toEqual([]);
    });

    it('lists only shared surfaces in the Shared Surfaces section', () => {
        const store = storeWithLabels();

        expect(labels(store.surfacesTree())).toEqual(['CRM access', 'Web search']);
    });

    it('creates a new agent and a new shared surface with the labels ticked in their filters', () => {
        const sent: SentBodies = { agents: [], surfaces: [] };
        const store = loadStore({
            agents: [],
            agentLabels: [labelDto(SALES, 'Sales'), labelDto(SUPPORT, 'Support')],
            surfaceLabels: [labelDto(PLAYBOOKS, 'Playbooks')],
            sent,
        });
        store.agentLabels.filter.set([String(SALES), UNLABELED_FILTER_VALUE]);
        store.surfaceLabels.filter.set([String(PLAYBOOKS)]);

        store.beginCreateAgent();
        store.saveNewAgent({ name: 'Closer' }).subscribe();
        store.beginCreateSurface();
        store.saveNewSurface({ name: 'Pricing' } as CreateSurfaceRequest);

        expect(sent.agents.map((body) => body.labels)).toEqual([[SALES]]);
        expect(sent.surfaces.map((body) => body.labels)).toEqual([[PLAYBOOKS]]);
    });
});

const AGENTS_URL = '/api/agent-definitions/';
const SURFACES_URL = '/api/surfaces/';
const AGENT_LABELS_URL = '/api/agent-labels/';
const SURFACE_LABELS_URL = '/api/surface-labels/';

function agentOf(id: number, name: string): AgentDefinition {
    return {
        id,
        org: 1,
        name,
        labels: [],
        description: '',
        instructions: '',
        instruction_list: [],
        llm_config: null,
        use_default_llm_config: false,
        fallback_llm_config: null,
        agent_definition_realtime_config_id: null,
        has_realtime_definition: false,
        default_surfaces: [],
        metadata: {},
        max_iter: 20,
        max_rpm: 10,
        max_execution_time: 60,
        max_retry_limit: 2,
        default_temperature: 0.7,
        max_tool_calls: 15,
        tool_timeout: 300,
        max_consecutive_failures: 3,
        schema_max_retries: 2,
        created_at: '2026-10-29T09:00:00Z',
        created_by: { id: 1, display_name: 'Ivan Bohun', avatar_url: null },
        last_edited_by: null,
        last_edited_at: null,
    };
}

/** The real store and its real API services, over a fake HTTP backend. */
function storeOverFakeBackend(providers: Provider[] = []): { store: AgentsPageStore; backend: HttpTestingController } {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            { provide: PermissionsService, useValue: { can: () => true } },
            AgentsPageStore,
            // Only reloaded after a failed surface save, which these tests never make.
            { provide: SurfaceCatalogsStore, useValue: {} },
            ...providers,
        ],
    });
    return { store: TestBed.inject(AgentsPageStore), backend: TestBed.inject(HttpTestingController) };
}

/** One page of a list endpoint, as the API answers it. */
const page = <T>(results: T[]) => ({ count: results.length, next: null, previous: null, results });

const isGet = (url: string) => (request: { method: string; url: string }) =>
    request.method === 'GET' && request.url === url;

/** Opens the page: the store loads agents, surfaces and both label trees; the backend answers with these rows. */
function loadPage(
    store: AgentsPageStore,
    backend: HttpTestingController,
    agents: AgentDefinition[],
    surfaces: Surface[] = []
): void {
    store.load();
    backend.expectOne(isGet(AGENTS_URL)).flush(page(agents));
    backend.expectOne(isGet(SURFACES_URL)).flush(page(surfaces));
    backend.expectOne(isGet(AGENT_LABELS_URL)).flush(page([]));
    backend.expectOne(isGet(SURFACE_LABELS_URL)).flush(page([]));
}

describe('AgentsPageStore: whether the agent shown is the one the latest draft was saved as', () => {
    let store: AgentsPageStore;
    let backend: HttpTestingController;

    beforeEach(() => ({ store, backend } = storeOverFakeBackend()));

    afterEach(() => backend.verify());

    /** Create agent, then a name: the backend creates the agent. */
    function createFromDraft(agent: AgentDefinition): void {
        store.beginCreateAgent();
        store.saveNewAgent({ name: agent.name });
        backend.expectOne({ method: 'POST', url: AGENTS_URL }).flush(agent);
    }

    it('is false while drafting, and true once the draft is saved and its agent is shown', () => {
        store.beginCreateAgent();
        expect(store.isSelectedAgentFromLatestDraft()).toBe(false);

        store.saveNewAgent({ name: 'CV Processor' });
        backend.expectOne({ method: 'POST', url: AGENTS_URL }).flush(agentOf(7, 'CV Processor'));

        expect(store.selectedAgent()?.id).toBe(7);
        expect(store.isSelectedAgentFromLatestDraft()).toBe(true);
    });

    it('stays false when the create fails, and the draft stays open to fix the name', () => {
        store.beginCreateAgent();

        store.saveNewAgent({ name: 'CV Processor' });
        backend
            .expectOne({ method: 'POST', url: AGENTS_URL })
            .flush({ name: ['Invalid name.'] }, { status: 400, statusText: 'Bad Request' });

        expect(store.isDraftingAgent()).toBe(true);
        expect(store.isSelectedAgentFromLatestDraft()).toBe(false);
    });

    it('is false for an agent that was there before', () => {
        loadPage(store, backend, [agentOf(3, 'Invoice Reader')]);
        createFromDraft(agentOf(7, 'CV Processor'));

        store.selectAgent(3);

        expect(store.isSelectedAgentFromLatestDraft()).toBe(false);
    });

    it('is false for the agent of an earlier draft once another draft begins, saved or not', () => {
        createFromDraft(agentOf(7, 'CV Processor'));

        store.beginCreateAgent();
        store.cancelDraft();
        store.selectAgent(7);

        expect(store.isSelectedAgentFromLatestDraft()).toBe(false);
    });
});

describe('AgentsPageStore duplicateAgent', () => {
    const COPY_URL = `${AGENTS_URL}3/copy/`;
    let store: AgentsPageStore;
    let backend: HttpTestingController;
    let toast: ToastService;

    beforeEach(() => {
        ({ store, backend } = storeOverFakeBackend());
        toast = TestBed.inject(ToastService);
        vi.spyOn(toast, 'error');
    });

    afterEach(() => backend.verify());

    it('adds the copy the server made, selects it and reloads surfaces so a surface cloned for it shows', () => {
        loadPage(store, backend, [agentOf(3, 'Invoice Reader')], [surface(20, 'Web search', [])]);

        store.duplicateAgent(3);
        backend.expectOne({ method: 'POST', url: COPY_URL }).flush(agentOf(8, 'Invoice Reader #2'));
        const clone = surface(22, 'Reader inbox', [], 8);
        backend.expectOne(isGet(SURFACES_URL)).flush(page([surface(20, 'Web search', []), clone]));

        expect(store.agents().map((row) => row.name)).toEqual(['Invoice Reader', 'Invoice Reader #2']);
        expect(store.selectedAgent()?.id).toBe(8);
        expect(store.surfaces().filter((row) => row.owner_agent === 8)).toEqual([clone]);
    });

    it('shows the server message and adds nothing when the copy is refused', () => {
        const message =
            'This agent owns surfaces, and copying it clones them, so it requires the Create permission on surfaces.';
        loadPage(store, backend, [agentOf(3, 'Invoice Reader')]);

        store.duplicateAgent(3);
        backend.expectOne({ method: 'POST', url: COPY_URL }).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'agent_with_owned_surfaces_requires_surfaces_create_permission',
                        detail: message,
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 403, statusText: 'Forbidden' }
        );

        expect(toast.error).toHaveBeenCalledExactlyOnceWith(message);
        expect(store.agents().map((row) => row.name)).toEqual(['Invoice Reader']);
        expect(store.saving()).toBe(false);
    });
});

describe('AgentsPageStore instruction list save errors', () => {
    const AGENT_URL = `${AGENTS_URL}3/`;
    const DUPLICATE_NAME = 'Instruction names must be unique.';
    let store: AgentsPageStore;
    let backend: HttpTestingController;
    let toast: ToastService;

    beforeEach(() => {
        ({ store, backend } = storeOverFakeBackend());
        toast = TestBed.inject(ToastService);
        vi.spyOn(toast, 'error');
        loadPage(store, backend, [agentOf(3, 'Invoice Reader')]);
        store.selectAgent(3);
        store.updateInstructionList(3, [
            { name: 'Qualify', content: 'a' },
            { name: 'Qualify', content: 'b' },
        ] as AgentDefinition['instruction_list']);
    });

    afterEach(() => backend.verify());

    it.each([
        [
            'the error envelope, on the list',
            {
                type: 'validation_error',
                errors: [{ code: 'invalid', detail: DUPLICATE_NAME, attr: 'instruction_list' }],
            },
        ],
        [
            'the error envelope, on one item',
            {
                type: 'validation_error',
                errors: [{ code: 'invalid', detail: DUPLICATE_NAME, attr: 'instruction_list.1.name' }],
            },
        ],
    ])('shows a refusal of the list read from %s under the list, not in a toast', (_shape, body) => {
        backend.expectOne({ method: 'PATCH', url: AGENT_URL }).flush(body, { status: 400, statusText: 'Bad Request' });

        expect(store.selectedAgentInstructionListError()).toBe(DUPLICATE_NAME);
        expect(toast.error).not.toHaveBeenCalled();
    });

    it('toasts a refusal of anything else with its field in front', () => {
        const body = {
            type: 'validation_error',
            errors: [{ code: 'locked', detail: 'The agent is locked.', attr: 'name' }],
        };
        backend.expectOne({ method: 'PATCH', url: AGENT_URL }).flush(body, { status: 400, statusText: 'Bad Request' });

        expect(store.selectedAgentInstructionListError()).toBeNull();
        expect(toast.error).toHaveBeenCalledExactlyOnceWith('name: The agent is locked.');
    });
});

describe('AgentsPageStore agent export', () => {
    const EXPORT_JOBS_URL = `${AGENTS_URL}export-jobs/`;
    const JOB_URL = '/api/transfer-jobs/job-1/';
    const DOWNLOAD_URL = '/api/transfer-jobs/job-1/download/?ticket=t-1';
    let store: AgentsPageStore;
    let backend: HttpTestingController;
    let toast: ToastService;
    let downloads: string[];
    /** What the export options dialog answers; the user exports with knowledge unless a test says otherwise. */
    let exportOptionsAnswer: Observable<ExportOptions>;
    let exportOptionsAsked: { count: number; plural: string }[];

    beforeEach(() => {
        downloads = [];
        exportOptionsAnswer = of({ includeKnowledge: true });
        exportOptionsAsked = [];
        vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
            downloads.push(this.href);
        });
        ({ store, backend } = storeOverFakeBackend([
            {
                provide: ExportOptionsDialogService,
                useValue: {
                    ask: (count: number, labels: { plural: string }) => {
                        exportOptionsAsked.push({ count, plural: labels.plural });
                        return exportOptionsAnswer;
                    },
                },
            },
        ]));
        toast = TestBed.inject(ToastService);
        vi.spyOn(toast, 'error');
        loadPage(store, backend, [agentOf(1, 'Alpha'), agentOf(2, 'Beta'), agentOf(3, 'Gamma')]);
    });

    afterEach(() => {
        backend.verify();
        vi.restoreAllMocks();
    });

    /** The server accepts the export job; returns the ids it was asked to export. */
    function acceptExportJob(): unknown {
        const start = backend.expectOne({ method: 'POST', url: EXPORT_JOBS_URL });
        start.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
        return start.request.body;
    }

    /** The job completes with `excluded` left out, and the server hands out a download ticket for its archive. */
    async function finishExportJob(excluded: { entity_type: string; entity_id: number; name: string | null }[] = []) {
        (await vi.waitFor(() => backend.expectOne(JOB_URL))).flush({
            id: 'job-1',
            kind: 'export',
            main_entity: 'AgentDefinition',
            status: 'completed',
            display_name: 'Beta',
            file_name: 'agent_Beta_2026-11-16.zip',
            result: { excluded },
            error: null,
            created_at: '2026-11-16T10:00:00Z',
            finished_at: '2026-11-16T10:01:00Z',
            expires_at: null,
        });
        backend
            .expectOne({ method: 'POST', url: '/api/transfer-jobs/job-1/download-ticket/' })
            .flush({ download_url: DOWNLOAD_URL });
    }

    it('starts every export with nothing ticked', () => {
        store.toggleAgentSelection(1);

        store.startAgentExport();

        expect(store.agentExportMode()).toBe(true);
        expect(store.selectedAgentIds().size).toBe(0);
    });

    it('exports only the ticked agents that still exist in one job, leaves export mode and downloads the archive', async () => {
        store.startAgentExport();
        store.toggleAgentSelection(1);
        store.toggleAgentSelection(3);
        store.toggleAgentSelection(99);

        store.confirmAgentExport();

        expect(exportOptionsAsked).toEqual([{ count: 2, plural: 'agents' }]);
        expect(acceptExportJob()).toEqual({ ids: [1, 3], include_knowledge: true });
        expect(store.agentExportMode()).toBe(false);
        expect(store.selectedAgentIds().size).toBe(0);
        await finishExportJob();
        expect(downloads).toEqual([expect.stringContaining(DOWNLOAD_URL)]);
    });

    it('exports the agents without their knowledge when the user clears it', () => {
        exportOptionsAnswer = of({ includeKnowledge: false });

        store.exportAgent(2);

        const start = backend.expectOne({ method: 'POST', url: EXPORT_JOBS_URL });
        expect(start.request.body).toEqual({ ids: [2], include_knowledge: false });
        // Refused, so no job is polled after the test.
        start.flush(
            { type: 'client_error', errors: [{ code: 'too_many_jobs', detail: 'Busy.', attr: null, context: null }] },
            { status: 429, statusText: 'Too Many Requests' }
        );
    });

    it('exports nothing and keeps export mode and the ticks when the user cancels the export options', () => {
        exportOptionsAnswer = EMPTY;
        store.startAgentExport();
        store.toggleAgentSelection(2);

        store.confirmAgentExport();

        backend.expectNone(EXPORT_JOBS_URL);
        expect(store.agentExportMode()).toBe(true);
        expect([...store.selectedAgentIds()]).toEqual([2]);
    });

    it('starts no export job with nothing ticked, and stays in export mode', () => {
        store.startAgentExport();

        store.confirmAgentExport();

        expect(exportOptionsAsked).toEqual([]);
        backend.expectNone(EXPORT_JOBS_URL);
        expect(store.agentExportMode()).toBe(true);
    });

    it('exports nothing for an agent that is no longer in the list', () => {
        store.exportAgent(99);

        expect(exportOptionsAsked).toEqual([]);
        backend.expectNone(EXPORT_JOBS_URL);
    });

    it.each([
        {
            status: 404,
            statusText: 'Not Found',
            code: 'export_entities_not_found',
            message: 'Some agents were not found.',
        },
        { status: 403, statusText: 'Forbidden', code: 'permission_denied', message: 'You may not export agents.' },
    ])(
        "shows the server's reason when it refuses the export with $status, and keeps the ticks to try again",
        ({ status, statusText, code, message }) => {
            store.startAgentExport();
            store.toggleAgentSelection(2);

            store.confirmAgentExport();
            backend
                .expectOne({ method: 'POST', url: EXPORT_JOBS_URL })
                .flush(
                    { type: 'client_error', errors: [{ code, detail: message, attr: null, context: null }] },
                    { status, statusText }
                );
            backend.match((request) => request.method === 'GET');

            expect(toast.error).toHaveBeenCalledExactlyOnceWith(message);
            expect(store.agentExportMode()).toBe(true);
            expect([...store.selectedAgentIds()]).toEqual([2]);
            expect(downloads).toEqual([]);
        }
    );

    it('loads the agents again when an agent to export is gone', () => {
        store.exportAgent(2);
        backend.expectOne({ method: 'POST', url: EXPORT_JOBS_URL }).flush(
            {
                type: 'client_error',
                errors: [{ code: 'export_entities_not_found', detail: 'Not found.', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );

        backend.expectOne(isGet(AGENTS_URL)).flush(page([agentOf(1, 'Alpha'), agentOf(3, 'Gamma')]));
        backend.expectOne(isGet(SURFACES_URL)).flush(page([]));
        backend.expectOne(isGet(AGENT_LABELS_URL)).flush(page([]));
        backend.expectOne(isGet(SURFACE_LABELS_URL)).flush(page([]));

        expect(store.agents().map((row) => row.name)).toEqual(['Alpha', 'Gamma']);
    });
});

describe('AgentsPageStore agent import', () => {
    const INSPECT_URL = `${AGENTS_URL}import/inspect/`;
    const IMPORT_URL = `${AGENTS_URL}import/`;
    const IMPORT_JOBS_URL = `${AGENTS_URL}import-jobs/`;
    const JOB_URL = '/api/transfer-jobs/job-1/';
    const ENVELOPE = JSON.stringify({ main_entity: 'AgentDefinition', version: 1 });
    let store: AgentsPageStore;
    let backend: HttpTestingController;
    let toast: ToastService;

    beforeEach(() => {
        ({ store, backend } = storeOverFakeBackend([
            { provide: SurfaceCatalogsStore, useValue: { reloadLoadedCatalogs: () => undefined } },
        ]));
        toast = TestBed.inject(ToastService);
        vi.spyOn(toast, 'success');
        vi.spyOn(toast, 'error');
    });

    afterEach(() => {
        backend.verify();
        vi.restoreAllMocks();
    });

    /** Clicks Import and returns the file picker, which the test fills in. */
    function openPicker(): HTMLInputElement {
        const picker = document.createElement('input');
        vi.spyOn(picker, 'click').mockImplementation(() => undefined);
        const createElement = vi.spyOn(document, 'createElement').mockReturnValueOnce(picker);
        store.importAgents();
        createElement.mockRestore();
        return picker;
    }

    /** The user picks `file`; the server finds no code to review in it. */
    async function pickWithNothingToReview(file: File): Promise<void> {
        const picker = openPicker();
        Object.defineProperty(picker, 'files', { value: [file] });
        picker.dispatchEvent(new Event('change'));
        (await vi.waitFor(() => backend.expectOne({ method: 'POST', url: INSPECT_URL }))).flush({ review_items: [] });
    }

    function importJob(status: 'completed' | 'failed', error: { code: string; message: string } | null = null) {
        return {
            id: 'job-1',
            kind: 'import',
            main_entity: 'AgentDefinition',
            status,
            display_name: 'agents.zip',
            file_name: 'agents.zip',
            result: status === 'completed' ? { AgentDefinition: { total: 1 } } : null,
            error,
            created_at: '2026-11-17T10:00:00Z',
            finished_at: '2026-11-17T10:01:00Z',
            expires_at: null,
        };
    }

    /** The store reloads the agents, surfaces and both label trees. */
    function expectReload(): void {
        backend.expectOne(isGet(AGENTS_URL)).flush(page([]));
        backend.expectOne(isGet(SURFACES_URL)).flush(page([]));
        backend.expectOne(isGet(AGENT_LABELS_URL)).flush(page([]));
        backend.expectOne(isGet(SURFACE_LABELS_URL)).flush(page([]));
    }

    it('imports an archive as a job, and reports success and reloads only once the job has finished', async () => {
        const archive = storedZip('agents.zip', { 'export.json': ENVELOPE });

        await pickWithNothingToReview(archive);

        const start = backend.expectOne((request) => request.method === 'POST' && request.url === IMPORT_JOBS_URL);
        expect(start.request.body).toBe(archive);
        expect(start.request.params.get('file_name')).toBe('agents.zip');
        start.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
        backend.expectNone(IMPORT_URL);
        expect(toast.success).not.toHaveBeenCalled();

        (await vi.waitFor(() => backend.expectOne(JOB_URL))).flush(importJob('completed'));

        expect(toast.success).toHaveBeenCalledOnce();
        expectReload();
    });

    it("shows the server's reason when the import job fails, and reloads nothing", async () => {
        await pickWithNothingToReview(storedZip('agents.zip', { 'export.json': ENVELOPE }));
        backend
            .expectOne((request) => request.url === IMPORT_JOBS_URL)
            .flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });

        (await vi.waitFor(() => backend.expectOne(JOB_URL))).flush(
            importJob('failed', { code: 'invalid_archive', message: 'The archive has no agents.' })
        );

        expect(toast.error).toHaveBeenCalledExactlyOnceWith('The archive has no agents.');
        expect(toast.success).not.toHaveBeenCalled();
    });

    it('imports a plain JSON export straight away, with no job', async () => {
        await pickWithNothingToReview(new File([ENVELOPE], 'agents.json', { type: 'application/json' }));

        backend.expectOne({ method: 'POST', url: IMPORT_URL }).flush({});
        backend.expectNone((request) => request.url === IMPORT_JOBS_URL);

        expect(toast.success).toHaveBeenCalledOnce();
        expectReload();
    });
});

describe('AgentsPageStore surface usage', () => {
    const flowUsage = (flowName: string): SurfaceUsage => ({
        ...NO_USAGE,
        flows: [{ flowId: 7, flowName, nodes: [] }],
    });

    /** Lets the resource's effect start its request and the (synchronous) fake answer land. */
    async function settle(): Promise<void> {
        TestBed.tick();
        await Promise.resolve();
        TestBed.tick();
    }

    it('drops the answer of the previous surface when another is selected', async () => {
        const pending = new Subject<SurfaceUsage>();
        const getUsage = (id: number): Observable<SurfaceUsage> => (id === 10 ? pending : of(flowUsage('flow of 11')));
        const store = loadStore({
            agents: [],
            surfaces: [surface(10, 'CRM access', []), surface(11, 'Billing', [])],
            getUsage,
        });
        store.selectSurface(10);
        await settle();

        store.selectSurface(11);
        await settle();
        pending.next(flowUsage('stale flow of 10'));
        await settle();

        expect(store.selectedSurfaceUsage.value()?.flows[0].flowName).toBe('flow of 11');
    });

    it('loads again once an agent starts using the selected surface', async () => {
        const getUsage = vi.fn(() => of(NO_USAGE));
        const holder = agent(1, 'Researcher', []);
        const store = loadStore({ agents: [holder], surfaces: [surface(10, 'CRM access', [])], getUsage });
        store.selectSurface(10);
        await settle();
        expect(getUsage).toHaveBeenCalledTimes(1);

        store.agents.set([{ ...holder, default_surfaces: [{ surface: 10, place: 'chat' }] }]);
        await settle();

        expect(getUsage).toHaveBeenCalledTimes(2);
    });

    it.each<[string, (holder: AgentDefinition, other: AgentDefinition) => AgentDefinition[]]>([
        [
            'an agent is renamed without touching the selected surface',
            (holder, other) => [{ ...holder, name: 'Renamed' }, other],
        ],
        ['only the order of the agents changes', (holder, other) => [other, holder]],
    ])('does not load again when %s', async (_description, change) => {
        const getUsage = vi.fn(() => of(NO_USAGE));
        const holder = agent(1, 'Researcher', [], [10]);
        const other = agent(2, 'Writer', [], [10]);
        const store = loadStore({ agents: [holder, other], surfaces: [surface(10, 'CRM access', [])], getUsage });
        store.selectSurface(10);
        await settle();
        expect(getUsage).toHaveBeenCalledTimes(1);

        store.agents.set(change(holder, other));
        await settle();

        expect(getUsage).toHaveBeenCalledTimes(1);
    });

    it('reports a failed load for the delete confirmation as null and tells the user', () => {
        const error = vi.fn();
        const store = loadStore({
            agents: [],
            getUsage: () => throwError(() => new Error('boom')),
        });
        TestBed.inject(ToastService).error = error;
        let result: SurfaceUsage | null | undefined;

        store.loadSurfaceUsage(10).subscribe((usage) => (result = usage));

        expect(result).toBeNull();
        expect(error).toHaveBeenCalledOnce();
    });
});

describe('AgentsPageStore surface copies and file access refusals', () => {
    const VISIBLE_ROW: SurfaceStorageItem = {
        storage_file: 7,
        can_list: 'allow',
        can_view: 'allow',
        can_edit: 'unset',
        can_delete: 'unset',
    };
    const HIDDEN_ROW: SurfaceStorageItem = {
        storage_file: null,
        can_list: 'unset',
        can_view: 'allow',
        can_edit: 'unset',
        can_delete: 'unset',
        reference_names: { storage_file: 'salaries.xlsx' },
    };
    const RESEARCH = {
        id: 20,
        org: 1,
        name: 'Research',
        instructions: '',
        owner_agent: null,
        labels: [],
        python_tools: [],
        mcp_tools: [],
        storage_items: [VISIBLE_ROW, HIDDEN_ROW],
        knowledge: [],
        created_at: '',
        updated_at: '',
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    } as Surface;
    const FOLDER_REFUSAL_SENTENCE =
        'You can\'t give a machine view on the folder "hr": your role lacks View on something inside it.';
    const FOLDER_REFUSAL = entityRefusalEnvelope(FOLDER_REFUSAL_SENTENCE, {
        denied_entities: [{ entity_type: 'file', id: 31, name: 'hr', action: 'read' }],
    });
    let store: AgentsPageStore;
    let backend: HttpTestingController;
    let toast: ToastService;

    beforeEach(() => {
        ({ store, backend } = storeOverFakeBackend());
        toast = TestBed.inject(ToastService);
        vi.spyOn(toast, 'error');
        vi.spyOn(toast, 'warning');
    });

    afterEach(() => backend.verify());

    it('copies only the rows of files the user can see, and says once, without a number, that some were left out', () => {
        loadPage(store, backend, [], [RESEARCH]);

        store.duplicateSurface(RESEARCH.id);
        const request = backend.expectOne({ method: 'POST', url: SURFACES_URL });
        request.flush({ ...RESEARCH, ...request.request.body, id: 21 });

        expect(request.request.body.storage_items).toEqual([VISIBLE_ROW]);
        expect(toast.warning).toHaveBeenCalledOnce();
        const [warning] = vi.mocked(toast.warning).mock.calls[0];
        expect(warning).toContain("you don't have access to");
        expect(warning).not.toContain("can't see");
        expect(warning).not.toMatch(/\d/);
    });

    it.each([
        {
            case: 'a new surface',
            create: (pageStore: AgentsPageStore) =>
                pageStore.saveNewSurface({ name: 'Inbox', storage_items: [VISIBLE_ROW] }),
            surfaceId: null,
        },
        {
            case: 'a copy',
            create: (pageStore: AgentsPageStore) => pageStore.duplicateSurface(RESEARCH.id),
            surfaceId: RESEARCH.id,
        },
    ])('tells a refused file access of $case on its card, not in a toast', ({ create, surfaceId }) => {
        loadPage(store, backend, [], [RESEARCH]);

        create(store);
        backend
            .expectOne({ method: 'POST', url: SURFACES_URL })
            .flush(FOLDER_REFUSAL, { status: 403, statusText: 'Forbidden' });

        expect(store.surfaceSaveError()).toMatchObject({ surfaceId, fileAccessRefusal: FOLDER_REFUSAL_SENTENCE });
        expect(toast.error).not.toHaveBeenCalled();
    });
});

const SECTION_ORDER_KEY = 'agents-explorer/sectionOrder';

describe('AgentsPageStore section order', () => {
    beforeEach(() => localStorage.clear());
    afterEach(() => localStorage.clear());

    it.each<[string, string | null, string[]]>([
        ['nothing stored: the default order', null, ['agents', 'surfaces', 'tools']],
        [
            'a stored order, Agents kept first and the removed storage section and broken entries ignored',
            JSON.stringify(['storage', 'tools', 'agents', 42, 'surfaces']),
            ['agents', 'tools', 'surfaces'],
        ],
        ['a section the stored order misses goes last', JSON.stringify(['tools']), ['agents', 'tools', 'surfaces']],
        ['unreadable storage: the default order', '{not json', ['agents', 'surfaces', 'tools']],
    ])('loads %s', (_case, stored, expected) => {
        if (stored !== null) localStorage.setItem(SECTION_ORDER_KEY, stored);

        expect(loadStore({ agents: [] }).sectionOrder()).toEqual(expected);
    });

    it('moves a section and keeps the order for the next visit', () => {
        const store = loadStore({ agents: [] });

        store.moveSection('tools', 1);

        expect(store.sectionOrder()).toEqual(['agents', 'tools', 'surfaces']);
        expect(JSON.parse(localStorage.getItem(SECTION_ORDER_KEY)!)).toEqual(['agents', 'tools', 'surfaces']);
    });

    it.each<[string, ExplorerSectionId, number, ExplorerSectionId[]]>([
        ['puts a section dropped above Agents right under it', 'tools', 0, ['agents', 'tools', 'surfaces']],
        ['never moves Agents', 'agents', 2, ['agents', 'surfaces', 'tools']],
    ])('%s', (_case, id, index, expected) => {
        const store = loadStore({ agents: [] });

        store.moveSection(id, index);

        expect(store.sectionOrder()).toEqual(expected);
    });
});

describe('AgentsPageStore hidden sections', () => {
    beforeEach(() => localStorage.clear());
    afterEach(() => localStorage.clear());

    /** The sections shown on the next visit. */
    function shownSections(): ExplorerSectionId[] {
        TestBed.resetTestingModule();
        return [...loadStore({ agents: [] }).visibleSections()];
    }

    // Earlier versions stored the sections shown, and had no Tools section to hide.
    it.each<[string, string[], ExplorerSectionId[]]>([
        ['Tools, added since, shows', ['agents', 'surfaces'], ['agents', 'surfaces', 'tools']],
        ['hidden Shared Surfaces stay hidden', ['agents', 'storage'], ['agents', 'tools']],
    ])('reads what an earlier version stored: %s', (_case, stored, expected) => {
        localStorage.setItem('agents-explorer/visibleSections', JSON.stringify(stored));

        expect(shownSections()).toEqual(expected);
    });

    it('keeps Tools hidden on the next visit, whatever an earlier version stored', () => {
        localStorage.setItem('agents-explorer/visibleSections', JSON.stringify(['agents', 'surfaces', 'tools']));

        loadStore({ agents: [] }).setVisibleSections(new Set(['agents', 'surfaces']));

        expect(shownSections()).toEqual(['agents', 'surfaces']);
    });
});

describe("AgentsPageStore: what a section's actions apply to", () => {
    const SECTIONS = [
        {
            section: 'agents',
            select: (store: AgentsPageStore) => store.agentMultiSelection.selectAll(['agent:1', 'agent:2']),
            targets: (store: AgentsPageStore) => store.actionAgentIds(),
            deleteFirst: (store: AgentsPageStore) => store.deleteAgent(1),
        },
        {
            section: 'shared surfaces',
            select: (store: AgentsPageStore) => store.surfaceMultiSelection.selectAll(['surface:1', 'surface:2']),
            targets: (store: AgentsPageStore) => store.actionSurfaceIds(),
            deleteFirst: (store: AgentsPageStore) => store.deleteSurface(1),
        },
    ];
    const rows = () => ({
        agents: [agent(1, 'Closer'), agent(2, 'Researcher')],
        surfaces: [surface(1, 'CRM closer'), surface(2, 'Web researcher')],
    });

    it.each(SECTIONS)('the selected $section, less those the search hides', ({ select, targets }) => {
        const store = loadStore(rows());
        select(store);

        store.setSearch('researcher');

        expect(targets(store)).toEqual([2]);
    });

    it.each(SECTIONS)('the selected $section, less one deleted on its own', ({ select, targets, deleteFirst }) => {
        const store = loadStore(rows());
        select(store);

        deleteFirst(store);

        expect(targets(store)).toEqual([2]);
    });

    it('a deleted agent is no longer ticked for export', () => {
        const store = loadStore(rows());
        store.startAgentExport();
        store.toggleAgentSelection(1);
        store.toggleAgentSelection(2);

        store.deleteAgent(1);

        expect(store.selectedAgentCount()).toBe(1);
    });
});
