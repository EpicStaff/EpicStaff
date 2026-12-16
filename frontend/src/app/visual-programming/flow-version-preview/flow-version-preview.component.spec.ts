import { Dialog } from '@angular/cdk/dialog';
import { Type } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { FDragStartedEvent } from '@foblex/flow';
import { NodeType, UserSummary } from '@shared/models';
import { Subject } from 'rxjs';

import { GetGraphLightRequest, GraphVersionDto, RestoreWarning } from '../../features/flows/models/graph.model';
import {
    GraphVersionSnapshot,
    PreviewGraphVersionResponse,
    SnapshotNodeAuthorship,
} from '../../features/flows/models/graph-version-preview.model';
import { FlowsApiService } from '../../features/flows/services/flows-api.service';
import { PermissionsService } from '../../services/auth/permissions.service';
import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { FlowModel } from '../core/models/flow.model';
import { FlowGraphComponent } from '../flow-graph/flow-graph.component';
import { CdtExplanationStoreService } from '../services/cdt-explanation-store.service';
import { ClipboardService } from '../services/clipboard.service';
import { FlowService } from '../services/flow.service';
import { FlowDiffStateService } from '../services/flow-diff-state.service';
import { FlowReadOnlyService } from '../services/flow-readonly.service';
import { FlowTestRunService } from '../services/flow-test-run.service';
import { NodeAuthorshipStore } from '../services/node-authorship.store';
import { NodeFactoryService } from '../services/node-factory.service';
import { SavedFlowStateService } from '../services/saved-flow-state.service';
import { ScheduleTriggerRuntimeService } from '../services/schedule-trigger-runtime.service';
import { SidePanelService } from '../services/side-panel.service';
import { UndoRedoService } from '../services/undo-redo.service';
import { buildPreviewFlowModel } from '../utils/load';
import { liveClassificationTable, liveKeyValue, livePython, liveWebhook } from '../utils/testing/live-graph.fixture';
import { exported, liveGraphSnapshot } from '../utils/testing/version-snapshot.fixture';
import { FlowVersionPreviewComponent } from './flow-version-preview.component';

const EDITOR_SERVICES: Type<unknown>[] = [
    FlowService,
    UndoRedoService,
    FlowReadOnlyService,
    SidePanelService,
    SavedFlowStateService,
    ScheduleTriggerRuntimeService,
    ClipboardService,
    NodeFactoryService,
    CdtExplanationStoreService,
    FlowTestRunService,
    FlowDiffStateService,
];

const CREATOR: UserSummary = { id: 7, display_name: 'Ivan Bohun', avatar_url: null };
const LAST_EDITOR: UserSummary = { id: 8, display_name: 'Olena Pchilka', avatar_url: null };
const NOTHING_RECORDED: SnapshotNodeAuthorship = {
    created_by: null,
    created_at: null,
    last_edited_by: null,
    last_edited_at: null,
};

function version(id: number): GraphVersionDto {
    return { id, graph_id: 1, name: `Version ${id}`, description: '', created_at: '2026-01-01T00:00:00Z' };
}

const START_UUID = '00000000-0000-4000-8000-000000000001';
const PYTHON_UUID = '00000000-0000-4000-8000-000000000002';
const KEY_VALUE_UUID = '00000000-0000-4000-8000-000000000003';

/** A snapshot with a Start node and one Python node named after the version. */
function snapshotFor(pythonNodeName: string): GraphVersionSnapshot {
    return {
        nodes: [
            { id: 1, uuid: START_UUID, node_type: 'StartNode', node_name: '__start__', variables: {}, metadata: {} },
            {
                id: 2,
                uuid: PYTHON_UUID,
                node_type: 'PythonNode',
                node_number: 1,
                node_name: pythonNodeName,
                metadata: {},
                input_map: {},
                output_variable_path: null,
                test_input: {},
                python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: '' },
            },
        ],
        edge_list: [],
    };
}

/** `snapshotFor(pythonNodeName)` plus a Key-Value node (snapshot id 3) whose stored table the backend could not re-bind. */
function snapshotWithUnboundTable(pythonNodeName: string): GraphVersionSnapshot {
    const snapshot = snapshotFor(pythonNodeName);
    const keyValueNode = exported('KeyValueNode', {
        ...liveKeyValue,
        id: 3,
        uuid: KEY_VALUE_UUID,
        node_name: 'Remember',
        key_value_table: null,
        key_value_table_name: 'Customers',
    });
    return { ...snapshot, nodes: [...snapshot.nodes, keyValueNode] };
}

/** A `venv_ref_cleared` warning on a node of `liveGraphSnapshot`, for the venv of the code `field` names. */
function clearedVenvWarning(nodeId: number, nodeName: string, field: string): RestoreWarning {
    return {
        type: 'venv_ref_cleared',
        node_id: nodeId,
        node_name: nodeName,
        field,
        missing_id: 31,
        reason: 'venv not found or not in org',
    };
}

/** Venv warnings on each node type whose code has one: only the Python panel shows the venv field. */
const CLEARED_VENV_WARNINGS: RestoreWarning[] = [
    clearedVenvWarning(livePython.id, 'Python', 'python_code'),
    clearedVenvWarning(liveWebhook.id, 'Webhook', 'python_code'),
    clearedVenvWarning(liveClassificationTable.id, 'Classify', 'pre_python_code'),
    clearedVenvWarning(liveClassificationTable.id, 'Classify', 'post_python_code'),
];

const BINNED_SECRET_WARNING: RestoreWarning = {
    type: 'secret_in_recycle_bin',
    node_id: 2,
    node_name: 'Python',
    field: 'python_code',
    reason: 'Secret "API_KEY" is in the recycle bin.',
};

// jsdom has no ResizeObserver; the dialog buttons' collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Spies on every method of a root service instance. */
function spyOnAllMethods(service: object): ReturnType<typeof vi.spyOn>[] {
    const prototype = Object.getPrototypeOf(service) as object;
    return Object.getOwnPropertyNames(prototype)
        .filter((name) => name !== 'constructor')
        .filter((name) => typeof Object.getOwnPropertyDescriptor(prototype, name)?.value === 'function')
        .map((name) => vi.spyOn(service as Record<string, () => unknown>, name));
}

/** A live canvas holding the same nodes as `snapshotFor(pythonNodeName)` (same uuids, other canvas ids). */
function liveCanvasWith(pythonNodeName: string): FlowModel {
    return buildPreviewFlowModel(snapshotFor(pythonNodeName), new Map(), []).flow;
}

describe('FlowVersionPreviewComponent', () => {
    let responses: Map<number, Subject<PreviewGraphVersionResponse>>;
    let fixture: ComponentFixture<FlowVersionPreviewComponent>;
    let liveFlow: FlowModel;

    beforeEach(() => {
        responses = new Map();
        liveFlow = { nodes: [], connections: [], storageFilePermissions: [] };
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: FlowsApiService,
                    useValue: {
                        previewGraphVersion: (versionId: number) => {
                            const response = new Subject<PreviewGraphVersionResponse>();
                            responses.set(versionId, response);
                            return response;
                        },
                    },
                },
                { provide: Dialog, useValue: { open: vi.fn(), openDialogs: [] } },
                // A user who may edit flows: any read-only below comes from the preview itself.
                { provide: PermissionsService, useValue: { can: () => true } },
                // The live editor's store, which the flow page around the preview provides.
                NodeAuthorshipStore,
                // Loaded by the flow editor route before the page (and so the preview) opens.
                provideLoadedExecutionTimeoutLimits(),
            ],
        });
        // jsdom cannot lay out the Foblex canvas; the handlers under test do not need it.
        TestBed.overrideComponent(FlowGraphComponent, { set: { template: '<div #flowHost></div>', imports: [] } });
    });

    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    async function render(versionId: number): Promise<void> {
        fixture.componentRef.setInput('liveFlow', liveFlow);
        fixture.componentRef.setInput('version', version(versionId));
        fixture.detectChanges();
        // Not whenStable(): a loading resource keeps the app unstable until its response arrives.
        TestBed.tick();
        await Promise.resolve();
    }

    async function respond(versionId: number, pythonNodeName: string, warnings: RestoreWarning[] = []): Promise<void> {
        await respondWith(versionId, snapshotFor(pythonNodeName), warnings);
    }

    async function respondWith(
        versionId: number,
        snapshot: GraphVersionSnapshot,
        warnings: RestoreWarning[] = [],
        nodeAuthorship: Record<string, SnapshotNodeAuthorship> = {},
        resolvedSecrets: Record<string, number> = {}
    ): Promise<void> {
        const response = responses.get(versionId)!;
        response.next({ snapshot, warnings, node_authorship: nodeAuthorship, resolved_secrets: resolvedSecrets });
        response.complete();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    function previewFlowService(): FlowService {
        return fixture.debugElement.injector.get(FlowService);
    }

    function flowGraph(): FlowGraphComponent {
        return fixture.debugElement.query(By.directive(FlowGraphComponent)).componentInstance as FlowGraphComponent;
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    type PreviewTab = 'Preview' | 'Changes';

    function tabButton(tab: PreviewTab): HTMLButtonElement {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.preview-bar__tabs button')).find(
            (button) => button.textContent?.trim() === tab
        )!;
    }

    /**
     * The fit-to-screen spy of the shown graph. jsdom cannot lay out the Foblex canvas (the graph template is
     * emptied above), so the graph gets a stand-in canvas that only records being asked to fit.
     */
    function canvasFit(): ReturnType<typeof vi.fn> | null {
        const graph = fixture.debugElement.query(By.directive(FlowGraphComponent))?.componentInstance as
            | FlowGraphComponent
            | undefined;
        if (!graph) return null;
        graph['fCanvasComponent'] ??= { fitToScreen: vi.fn() } as unknown as FlowGraphComponent['fCanvasComponent'];
        return graph['fCanvasComponent'].fitToScreen as unknown as ReturnType<typeof vi.fn>;
    }

    function openTab(tab: PreviewTab): void {
        canvasFit();
        tabButton(tab).click();
        fixture.detectChanges();
    }

    function summaryText(): string | null {
        return element().querySelector('.preview-changes__summary')?.textContent?.trim() ?? null;
    }

    function previewNode(type: NodeType) {
        return previewFlowService()
            .nodes()
            .find((node) => node.type === type)!;
    }

    function statusOf(type: NodeType) {
        return fixture.debugElement.injector.get(FlowDiffStateService).nodeStatus(previewNode(type).id);
    }

    describe('Preview and Changes tabs', () => {
        it('shows what a restore does to the live canvas on Changes, and the version as saved again on Preview', async () => {
            liveFlow = liveCanvasWith('Live python');
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respond(1, 'Version python');
            const plainNodeIds = previewFlowService()
                .nodes()
                .map((node) => node.id);

            openTab('Changes');

            expect(previewNode(NodeType.PYTHON).node_name).toBe('Version python');
            expect(statusOf(NodeType.PYTHON)).toBe('changed');
            expect(statusOf(NodeType.START)).toBe('unchanged');
            expect(flowGraph().diffState()).not.toBeNull();
            expect(summaryText()).toContain('1 node');

            openTab('Preview');

            expect(flowGraph().diffState()).toBeNull();
            expect(summaryText()).toBeNull();
            expect(
                previewFlowService()
                    .nodes()
                    .map((node) => node.id)
            ).toEqual(plainNodeIds);
        });

        it('stays on Changes when another version is previewed, and compares that version', async () => {
            liveFlow = liveCanvasWith('Python');
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respond(1, 'Python');
            openTab('Changes');
            expect(statusOf(NodeType.PYTHON)).toBe('unchanged');

            await render(2);
            await respond(2, 'Renamed python');

            expect(previewNode(NodeType.PYTHON).node_name).toBe('Renamed python');
            expect(statusOf(NodeType.PYTHON)).toBe('changed');
            expect(summaryText()).toContain('1 node');
        });

        it('compares with the live canvas as it is when Changes is first opened', async () => {
            liveFlow = liveCanvasWith('Python');
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respond(1, 'Python');

            fixture.componentRef.setInput('liveFlow', liveCanvasWith('Renamed on the live canvas'));
            fixture.detectChanges();
            openTab('Changes');

            expect(statusOf(NodeType.PYTHON)).toBe('changed');
            expect(summaryText()).toContain('1 node');
        });

        it('shows the same comparison (and node ids) after going to Preview and back to Changes', async () => {
            liveFlow = liveCanvasWith('Python');
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respond(1, 'Python');
            openTab('Changes');
            const diffNodeIds = previewFlowService()
                .nodes()
                .map((node) => node.id);
            openTab('Preview');

            fixture.componentRef.setInput('liveFlow', liveCanvasWith('Renamed on the live canvas'));
            fixture.detectChanges();
            openTab('Changes');

            expect(
                previewFlowService()
                    .nodes()
                    .map((node) => node.id)
            ).toEqual(diffNodeIds);
            expect(statusOf(NodeType.PYTHON)).toBe('unchanged');
        });

        it('does not count a missing reference as a change', async () => {
            liveFlow = buildPreviewFlowModel(snapshotWithUnboundTable('Python'), new Map(), []).flow;
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respondWith(1, snapshotWithUnboundTable('Python'));

            openTab('Changes');

            // Shown, with no count of changes in it.
            expect(summaryText()).not.toBeNull();
            expect(summaryText()).not.toMatch(/\d/);
        });

        it('says a restore changes the flow files when only they change', async () => {
            const reportRow = { storage_file: 12, reference_names: { storage_file: 'reports/q3.xlsx' } };
            liveFlow = {
                ...liveCanvasWith('Python'),
                storageFilePermissions: [{ ...reportRow, actions: ['list'] }],
            };
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respondWith(1, {
                ...snapshotFor('Python'),
                storage_file_permissions: [{ ...reportRow, actions: ['list', 'read'] }],
            });

            openTab('Changes');

            expect(statusOf(NodeType.PYTHON)).toBe('unchanged');
            expect(summaryText()).toBe(
                'Restoring this version will only change the flow files, no nodes or connections.'
            );
        });
    });

    describe('missing-reference markers', () => {
        const DROPPED_SECRET_WARNING: RestoreWarning = {
            type: 'secret_declaration_dropped',
            node_id: 2,
            node_name: 'Python',
            field: 'python_code',
            missing_name: 'GONE_KEY',
            reason: 'Secret "GONE_KEY" no longer exists.',
        };

        function markedNodeTypes(): NodeType[] {
            const diffState = fixture.debugElement.injector.get(FlowDiffStateService);
            return previewFlowService()
                .nodes()
                .filter((node) => diffState.hasMissingReferences(node.id))
                .map((node) => node.type);
        }

        // Read from the preview's own FlowDiffStateService, which the nodes read for their marker: the graph
        // template is emptied in this spec (jsdom cannot lay out the Foblex canvas), so no node is in the DOM.
        it.each<{ steps: string; tabs: PreviewTab[] }>([
            { steps: 'Preview', tabs: [] },
            { steps: 'Changes', tabs: ['Changes'] },
            { steps: 'Changes, then back to Preview', tabs: ['Changes', 'Preview'] },
        ])(
            'on $steps, marks the node with a deleted secret and the one with an unbound Key-Value table',
            async ({ tabs }) => {
                liveFlow = buildPreviewFlowModel(snapshotWithUnboundTable('Python'), new Map(), []).flow;
                fixture = TestBed.createComponent(FlowVersionPreviewComponent);
                await render(1);
                await respondWith(1, snapshotWithUnboundTable('Python'), [DROPPED_SECRET_WARNING]);

                tabs.forEach(openTab);

                expect(markedNodeTypes()).toEqual([NodeType.PYTHON, NodeType.KEY_VALUE]);
            }
        );

        // The webhook and table panels have no venv field, so this marker and the warnings dialog are where
        // their cleared venv shows.
        it.each<{ steps: string; tabs: PreviewTab[] }>([
            { steps: 'Preview', tabs: [] },
            { steps: 'Changes', tabs: ['Changes'] },
        ])('on $steps, marks every node whose venv is gone, with or without a venv field', async ({ tabs }) => {
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respondWith(1, liveGraphSnapshot, CLEARED_VENV_WARNINGS);

            tabs.forEach(openTab);

            expect(markedNodeTypes().sort()).toEqual(
                [NodeType.PYTHON, NodeType.WEBHOOK_TRIGGER, NodeType.CLASSIFICATION_TABLE].sort()
            );
        });

        it('does not mark a node whose secret is only in the recycle bin', async () => {
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respond(1, 'Python', [BINNED_SECRET_WARNING]);

            expect(markedNodeTypes()).toEqual([]);
        });
    });

    it('is read-only inside and never touches the live (root) editor services or node authorship store', async () => {
        // Read the live service's state before spying on it: reading it afterwards would count as a call.
        expect(TestBed.inject(FlowReadOnlyService).isReadOnly()).toBe(false);
        const rootSpies = [...EDITOR_SERVICES, NodeAuthorshipStore].flatMap((service) =>
            spyOnAllMethods(TestBed.inject(service) as object)
        );
        fixture = TestBed.createComponent(FlowVersionPreviewComponent);
        expect(fixture.debugElement.injector.get(FlowReadOnlyService).isReadOnly()).toBe(true);

        await render(1);
        await respondWith(1, snapshotFor('Preview python'), [], { '2': { ...NOTHING_RECORDED, created_by: CREATOR } });
        const graph = flowGraph();
        const pythonNode = previewFlowService()
            .nodes()
            .find((node) => node.type === NodeType.PYTHON)!;
        expect(pythonNode.node_name).toBe('Preview python');

        // Empty selection: a real copy is handed to the live clipboard on purpose (covered below).
        graph['fFlowComponent'] = {
            getSelection: () => ({ fNodeIds: [], fGroupIds: [], fConnectionIds: [] }),
        } as unknown as FlowGraphComponent['fFlowComponent'];
        graph.onOpenNodePanel(pythonNode);
        graph.onDragStarted({ fData: { fNodeIds: [pythonNode.id] } } as unknown as FDragStartedEvent);
        graph.onCopy();
        graph.onDelete();
        graph.onDeleteNode(pythonNode);
        graph.onUndo();
        fixture.detectChanges();

        expect(fixture.debugElement.injector.get(SidePanelService).selectedNodeId()).toBe(pythonNode.id);
        for (const spy of rootSpies) {
            expect(spy, spy.getMockName()).not.toHaveBeenCalled();
        }
    });

    it('renders only the latest version when the version changes before the first loads', async () => {
        fixture = TestBed.createComponent(FlowVersionPreviewComponent);
        await render(1);
        const firstResponse = responses.get(1)!;
        await render(2);

        expect(firstResponse.observed).toBe(false);
        await respond(2, 'Second');
        firstResponse.next({ snapshot: snapshotFor('First'), warnings: [], node_authorship: {}, resolved_secrets: {} });
        fixture.detectChanges();

        const names = previewFlowService()
            .nodes()
            .map((node) => node.node_name);
        expect(names).toContain('Second');
        expect(names).not.toContain('First');
    });

    describe('warnings dialog', () => {
        beforeEach(() => {
            // The real dialog, so the warnings are read and clicked like a user does.
            TestBed.overrideProvider(Dialog, { useFactory: () => new Dialog() });
            vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        });

        afterEach(() => {
            TestBed.inject(Dialog).closeAll();
            vi.unstubAllGlobals();
        });

        function openWarnings(): HTMLElement[] {
            (element().querySelector('.preview-bar__warnings') as HTMLButtonElement).click();
            TestBed.tick();
            return Array.from(document.querySelectorAll<HTMLElement>('app-restore-warnings-dialog .warning-item'));
        }

        function warningText(item: HTMLElement): string {
            return item.textContent!.replace(/\s+/g, ' ').trim();
        }

        it('lists the backend warnings and the Key-Value table only the frontend finds, as text', async () => {
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respondWith(1, snapshotWithUnboundTable('Python'), [BINNED_SECRET_WARNING]);

            expect(element().querySelector('.preview-bar__warnings')?.textContent).toContain('2 warnings');
            const warnings = openWarnings().map(warningText);
            expect(warnings).toHaveLength(2);
            expect(warnings[0]).toContain('Python');
            expect(warnings[0]).toContain(BINNED_SECRET_WARNING.reason);
            expect(warnings[1]).toContain('Remember');
            expect(warnings[1]).toContain('Customers');
        });

        it('renders a table name as text, never as markup', async () => {
            const snapshot = snapshotWithUnboundTable('Python');
            const keyValueNode = { ...snapshot.nodes[2], key_value_table_name: '<img src=x onerror=alert(1)>' };
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
            await render(1);
            await respondWith(1, { ...snapshot, nodes: [...snapshot.nodes.slice(0, 2), keyValueNode] });

            const [item] = openWarnings();
            expect(item.querySelector('img')).toBeNull();
            expect(warningText(item)).toContain('Key-Value table "<img src=x onerror=alert(1)>"');
        });
    });

    it('hands nodes copied in the preview to the live clipboard', async () => {
        fixture = TestBed.createComponent(FlowVersionPreviewComponent);
        await render(1);
        await respond(1, 'Copied python');
        const pythonNode = previewFlowService()
            .nodes()
            .find((node) => node.type === NodeType.PYTHON)!;
        const previewClipboard = fixture.debugElement.injector.get(ClipboardService);
        previewClipboard.copy({ fNodeIds: [pythonNode.id], fGroupIds: [], fConnectionIds: [] });

        flowGraph().copied.emit();

        const liveClipboard = TestBed.inject(ClipboardService);
        expect(liveClipboard).not.toBe(previewClipboard);
        expect(liveClipboard.getClipboardData()?.nodes.map((node) => node.node_name)).toEqual(['Copied python']);
    });

    // The secrets list needs a permission members and viewers lack; the preview response alone is enough.
    it('links the declared secrets the backend resolved, and leaves out the ones it did not', async () => {
        const snapshot: GraphVersionSnapshot = {
            ...snapshotFor('Python'),
            secret_declarations: { nodes: { '2': { python_code: ['API_KEY', 'GONE_KEY'] } } },
        };
        fixture = TestBed.createComponent(FlowVersionPreviewComponent);
        await render(1);
        await respondWith(1, snapshot, [], {}, { API_KEY: 12 });

        const pythonNode = previewFlowService()
            .nodes()
            .find((node) => node.type === NodeType.PYTHON)!;
        expect(pythonNode.data).toEqual(expect.objectContaining({ secret_ids: [12], secret_names: ['API_KEY'] }));
    });

    it('previews an old snapshot that lacks fields newer exports carry', async () => {
        // Older exports: no graph metadata, edge lists or secret declarations; nodes without metadata
        // or the newer optional fields; python code without libraries.
        const oldSnapshot = {
            nodes: [
                { id: 1, node_type: 'StartNode', node_name: '__start__', variables: {} },
                {
                    id: 2,
                    node_type: 'PythonNode',
                    node_name: 'Old python',
                    input_map: {},
                    python_code: { code: 'def main(): pass', entrypoint: 'main' },
                },
            ],
        } as unknown as GraphVersionSnapshot;
        fixture = TestBed.createComponent(FlowVersionPreviewComponent);
        await render(1);
        await respondWith(1, oldSnapshot);

        const element = fixture.nativeElement as HTMLElement;
        expect(element.querySelector('.preview-state--warning')).toBeNull();
        expect(
            previewFlowService()
                .nodes()
                .map((node) => node.node_name)
        ).toContain('Old python');
    });

    describe('node authorship', () => {
        /** What this preview's own store gives the node details of the Start node (snapshot id 1) and the Python node (2). */
        function previewAuthorshipOfNodes(): SnapshotNodeAuthorship[] {
            const store = fixture.debugElement.injector.get(NodeAuthorshipStore);
            return previewFlowService()
                .nodes()
                .map((node) => store.authorshipOf(node));
        }

        beforeEach(() => {
            fixture = TestBed.createComponent(FlowVersionPreviewComponent);
        });

        it('gives each node the authorship the version recorded for it, and dashes to a node it has none for', async () => {
            const pythonAuthorship: SnapshotNodeAuthorship = {
                created_by: CREATOR,
                created_at: '2026-03-12T13:28:23Z',
                last_edited_by: LAST_EDITOR,
                last_edited_at: '2026-04-01T09:05:00Z',
            };
            await render(1);
            await respondWith(1, snapshotFor('Python'), [], { '2': pythonAuthorship });

            expect(previewAuthorshipOfNodes()).toEqual([NOTHING_RECORDED, pythonAuthorship]);
        });

        it('keeps each node its recorded authorship when the canvas is rebuilt with new node ids', async () => {
            const pythonAuthorship: SnapshotNodeAuthorship = { ...NOTHING_RECORDED, created_by: CREATOR };
            await render(1);
            await respondWith(1, snapshotFor('Python'), [], { '2': pythonAuthorship });
            const pythonNodeBefore = previewFlowService()
                .nodes()
                .find((node) => node.type === NodeType.PYTHON)!;

            // A new list of flows the user can open rebuilds the preview canvas.
            fixture.componentRef.setInput('flowsLight', [{ id: 99 } as GetGraphLightRequest]);
            fixture.detectChanges();

            const pythonNodeAfter = previewFlowService()
                .nodes()
                .find((node) => node.type === NodeType.PYTHON)!;
            expect(pythonNodeAfter.id).not.toBe(pythonNodeBefore.id);
            expect(previewAuthorshipOfNodes()).toEqual([NOTHING_RECORDED, pythonAuthorship]);
        });

        it('drops the authorship of the previous version when another version is previewed', async () => {
            const firstAuthorship: SnapshotNodeAuthorship = { ...NOTHING_RECORDED, created_by: CREATOR };
            const secondAuthorship: SnapshotNodeAuthorship = { ...NOTHING_RECORDED, created_by: LAST_EDITOR };
            await render(1);
            await respondWith(1, snapshotFor('First'), [], { '2': firstAuthorship });
            const firstPythonNode = previewFlowService()
                .nodes()
                .find((node) => node.type === NodeType.PYTHON)!;

            await render(2);
            await respondWith(2, snapshotFor('Second'), [], { '2': secondAuthorship });

            const store = fixture.debugElement.injector.get(NodeAuthorshipStore);
            expect(store.authorshipOf(firstPythonNode)).toEqual(NOTHING_RECORDED);
            expect(previewAuthorshipOfNodes()).toEqual([NOTHING_RECORDED, secondAuthorship]);
        });
    });
});
