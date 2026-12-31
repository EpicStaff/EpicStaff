import { TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { BinnedModelConfigsService, DefaultModelsStorageService } from '@shared/services';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ClassificationDecisionTableData, PromptConfig } from '../core/models/classification-decision-table.model';
import { ConnectionModel } from '../core/models/connection.model';
import {
    AgentNodeModel,
    ClassificationDecisionTableNodeModel,
    NodeModel,
    ScheduleTriggerNodeModel,
} from '../core/models/node.model';
import { mapPythonNodeToModel } from '../utils/load/nodes/python-node.mapper';
import { mapScheduleTriggerNodeToModel } from '../utils/load/nodes/schedule-trigger-node.mapper';
import { LIVE_NODE_UUID, liveGraph, livePython } from '../utils/testing/live-graph.fixture';
import { ClipboardService } from './clipboard.service';
import { FlowService } from './flow.service';

function canvasNode(id: string, type: NodeType, overrides: Partial<NodeModel> = {}): NodeModel {
    return {
        id,
        backendId: 10,
        type,
        node_name: 'Node',
        data: {},
        position: { x: 0, y: 0 },
        ports: [],
        input_map: {},
        output_variable_path: null,
        size: { width: 200, height: 100 },
        ...overrides,
    } as NodeModel;
}

describe('ClipboardService paste', () => {
    let flowService: FlowService;
    let clipboard: ClipboardService;

    beforeEach(() => {
        flowService = TestBed.inject(FlowService);
        clipboard = TestBed.inject(ClipboardService);
    });

    function copyAndPaste(...nodes: NodeModel[]): NodeModel[] {
        flowService.setFlow({ nodes, connections: [] });
        clipboard.copy({ fNodeIds: nodes.map((node) => node.id), fConnectionIds: [], fGroupIds: [] });
        return clipboard.paste({ x: 400, y: 400 }).newNodes;
    }

    it('keeps the copied name and gives the copy the next number', () => {
        const original = canvasNode('python-1', NodeType.PYTHON, { node_name: 'My custom', nodeNumber: 5 });
        flowService.setNodeNumberFloor(7);

        const [copy] = copyAndPaste(original);

        expect(copy.node_name).toBe('My custom');
        expect(copy.nodeNumber).toBe(8);
    });

    it('numbers the copies in the order of the source numbers, not the selection order', () => {
        const ninth = canvasNode('python-9', NodeType.PYTHON, { node_name: 'Nine', nodeNumber: 9 });
        const fifth = canvasNode('task-5', NodeType.TASK, { node_name: 'Five', nodeNumber: 5 });
        const seventh = canvasNode('python-7', NodeType.PYTHON, { node_name: 'Seven', nodeNumber: 7 });
        flowService.setNodeNumberFloor(11);

        const copies = copyAndPaste(ninth, fifth, seventh);

        expect(copies.map((copy) => [copy.node_name, copy.nodeNumber])).toEqual([
            ['Nine', 14],
            ['Five', 12],
            ['Seven', 13],
        ]);
    });

    it('numbers a copied note-and-nodes selection without a note using up a number', () => {
        const seventh = canvasNode('python-7', NodeType.PYTHON, { node_name: 'Seven', nodeNumber: 7 });
        const note = canvasNode('note-1', NodeType.NOTE, { node_name: 'Remember this' });
        const fifth = canvasNode('task-5', NodeType.TASK, { node_name: 'Five', nodeNumber: 5 });
        flowService.setNodeNumberFloor(11);

        const copies = copyAndPaste(seventh, note, fifth);

        expect(copies.map((copy) => [copy.node_name, copy.nodeNumber])).toEqual([
            ['Seven', 13],
            ['Remember this', undefined],
            ['Five', 12],
        ]);
    });

    it('numbers a copy of a node that has no number last', () => {
        const legacy = canvasNode('python-1', NodeType.PYTHON, { node_name: 'Legacy' });
        const fifth = canvasNode('task-5', NodeType.TASK, { node_name: 'Five', nodeNumber: 5 });
        const seventh = canvasNode('python-7', NodeType.PYTHON, { node_name: 'Seven', nodeNumber: 7 });
        flowService.setNodeNumberFloor(11);

        const copies = copyAndPaste(legacy, fifth, seventh);

        expect(copies.map((copy) => [copy.node_name, copy.nodeNumber])).toEqual([
            ['Legacy', 14],
            ['Five', 12],
            ['Seven', 13],
        ]);
    });

    it("gives a copied agent no backend id, a new uuid and tasks without the source's ids, keeping their context by temp id", () => {
        const task = { name: 'Draft', instructions: '', output_schema: {} };
        const agent = canvasNode('agent-1', NodeType.AGENT, {
            nodeUuid: 'source-uuid',
            data: {
                tasks: [
                    { ...task, id: 900, tempId: 'source-draft', contextRefs: [] },
                    { ...task, name: 'Review', id: 901, tempId: 'source-review', contextRefs: [{ id: 900 }] },
                    // Added since the last save: no id yet, and its context names the others by temp id.
                    {
                        ...task,
                        name: 'Publish',
                        tempId: 'source-publish',
                        contextRefs: [{ tempId: 'source-review' }],
                    },
                ],
            },
        } as Partial<NodeModel>);

        const [copy] = copyAndPaste(agent);

        expect(copy.backendId).toBeNull();
        expect(copy.nodeUuid).toEqual(expect.any(String));
        expect(copy.nodeUuid).not.toBe('source-uuid');
        const [draft, review, publish] = (copy as AgentNodeModel).data.tasks;
        expect([draft.id, review.id, publish.id]).toEqual([undefined, undefined, undefined]);
        expect([draft.tempId, review.tempId, publish.tempId]).not.toContain('source-draft');
        expect(review.contextRefs).toEqual([{ tempId: draft.tempId }]);
        expect(publish.contextRefs).toEqual([{ tempId: review.tempId }]);
    });

    describe('schedule trigger runtime state', () => {
        const runtimeState = {
            isActive: true,
            currentRuns: 3,
            nextRunDateTime: '2026-10-15T09:00:00',
            missedRunAt: '2026-10-14T09:00:00',
        };

        function runningSchedule(): ScheduleTriggerNodeModel {
            const [storedSchedule] = liveGraph.schedule_trigger_node_list;
            const node = mapScheduleTriggerNodeToModel(storedSchedule);
            return { ...node, data: { ...node.data, ...runtimeState } };
        }

        it("starts a pasted schedule switched off, with none of its source's runs, next run or missed run", () => {
            const source = runningSchedule();

            const [copy] = copyAndPaste(source);

            expect((copy as ScheduleTriggerNodeModel).data).toEqual({
                ...source.data,
                isActive: false,
                currentRuns: 0,
                nextRunDateTime: null,
                missedRunAt: null,
            });
            const sourceOnCanvas = flowService
                .nodes()
                .find((node) => node.id === source.id) as ScheduleTriggerNodeModel;
            expect(sourceOnCanvas.data).toEqual(expect.objectContaining(runtimeState));
        });

        it('leaves the same fields of another node type as they are', () => {
            const python = canvasNode('python-1', NodeType.PYTHON, { data: { ...runtimeState } } as Partial<NodeModel>);

            const [copy] = copyAndPaste(python);

            expect(copy.data).toEqual(expect.objectContaining(runtimeState));
        });
    });

    describe('decision table next-node refs', () => {
        function tableNode(id: string, type: NodeType.TABLE | NodeType.CLASSIFICATION_TABLE): NodeModel {
            return canvasNode(id, type, {
                data: {
                    table: {
                        default_next_node: 'original-default',
                        next_error_node: 'original-error',
                        condition_groups: [
                            { group_name: 'Billing', route_code: 'billing', next_node: 'original-billing' },
                            { group_name: 'Support', route_code: 'support', next_node: 'original-support' },
                        ],
                    },
                },
            } as Partial<NodeModel>);
        }

        function tableOf(node: NodeModel): {
            default_next_node: string | null;
            next_error_node: string | null;
            condition_groups: { next_node: string | null }[];
        } {
            return (node.data as { table: ReturnType<typeof tableOf> }).table;
        }

        it.each([NodeType.TABLE, NodeType.CLASSIFICATION_TABLE] as const)(
            'drops the original targets from a %s pasted without them',
            (type) => {
                const [copy] = copyAndPaste(tableNode('table-1', type));

                const table = tableOf(copy);
                expect(table.default_next_node).toBeNull();
                expect(table.next_error_node).toBeNull();
                expect(table.condition_groups.map((group) => group.next_node)).toEqual([null, null]);
            }
        );

        it('points a pasted classification table at the pasted copy of its route target', () => {
            const cdt = tableNode('cdt-1', NodeType.CLASSIFICATION_TABLE);
            const target = canvasNode('python-1', NodeType.PYTHON, { node_name: 'Billing handler' });
            const connection: ConnectionModel = {
                id: 'cdt-1_decision-route-billing+python-1_python-in',
                category: 'default',
                behavior: 'fixed',
                type: 'bezier',
                data: null,
                sourceNodeId: 'cdt-1',
                targetNodeId: 'python-1',
                sourcePortId: 'cdt-1_decision-route-billing',
                targetPortId: 'python-1_python-in',
            };
            flowService.setFlow({ nodes: [cdt, target], connections: [connection] });
            clipboard.copy({ fNodeIds: ['cdt-1', 'python-1'], fConnectionIds: [], fGroupIds: [] });

            const { newNodes, newConnections } = clipboard.paste({ x: 400, y: 400 });

            const [cdtCopy, targetCopy] = newNodes;
            expect(targetCopy.id).not.toBe('python-1');
            expect(tableOf(cdtCopy).condition_groups.map((group) => group.next_node)).toEqual([targetCopy.id, null]);
            expect(tableOf(cdtCopy).default_next_node).toBeNull();
            expect(newConnections).toEqual([
                expect.objectContaining({
                    sourcePortId: `${cdtCopy.id}_decision-route-billing`,
                    targetPortId: `${targetCopy.id}_python-in`,
                }),
            ]);
        });
    });
});

describe('ClipboardService paste of a decision table with a model configuration in the recycle bin', () => {
    const BINNED_LLM = 7;
    const LIVE_LLM = 3;
    const BINNED_DECISION = 9;

    function prompt(fields: Partial<PromptConfig>): PromptConfig {
        return {
            prompt_text: 'Is it spam?',
            llm_config: null,
            output_schema: null,
            result_variable: 'spam',
            variable_mappings: {},
            ...fields,
        };
    }

    function pastedTable(
        table: Partial<ClassificationDecisionTableData>,
        cdtOrgDefault: number | null = null
    ): { copy: ClassificationDecisionTableData; source: ClassificationDecisionTableData } {
        const binned = TestBed.inject(BinnedModelConfigsService);
        binned.add('llm', [{ id: BINNED_LLM, name: 'Old chat' }]);
        binned.add('decision', [{ id: BINNED_DECISION, name: 'Old judge' }]);
        TestBed.inject(DefaultModelsStorageService).updateModelsInStorage({
            id: 1,
            agent_llm_config: null,
            flow_assistant_llm_config: null,
            cdt_llm_config: cdtOrgDefault,
            embedding_config: null,
        });
        const node = canvasNode('cdt-1', NodeType.CLASSIFICATION_TABLE, {
            data: { table: { condition_groups: [], default_next_node: null, next_error_node: null, ...table } },
        } as Partial<NodeModel>);
        const flowService = TestBed.inject(FlowService);
        const clipboard = TestBed.inject(ClipboardService);
        flowService.setFlow({ nodes: [node], connections: [] });
        clipboard.copy({ fNodeIds: ['cdt-1'], fConnectionIds: [], fGroupIds: [] });
        const [copy] = clipboard.paste({ x: 400, y: 400 }).newNodes;
        const tableOf = (candidate: NodeModel): ClassificationDecisionTableData =>
            (candidate as ClassificationDecisionTableNodeModel).data.table;
        return { copy: tableOf(copy), source: tableOf(flowService.nodes().find(({ id }) => id === 'cdt-1')!) };
    }

    function links(table: ClassificationDecisionTableData): object {
        return {
            default: table.default_llm_config,
            fallback: table.fallback_llm_config,
            prompts: Object.values(table.prompts!).map(({ llm_config, decision_config }) => [
                llm_config,
                decision_config,
            ]),
        };
    }

    // The server refuses a new node that links to a binned config, so keeping one would block the whole save.
    it('empties every link to a binned config, and leaves the source linked', () => {
        const { copy, source } = pastedTable({
            default_llm_config: BINNED_LLM,
            fallback_llm_config: BINNED_LLM,
            prompts: {
                ask: prompt({ llm_config: BINNED_LLM }),
                judge: prompt({ kind: 'decision', decision_config: BINNED_DECISION }),
            },
        });

        expect(links(copy)).toEqual({
            default: null,
            fallback: null,
            prompts: [
                [null, undefined],
                [null, null],
            ],
        });
        expect(links(source)).toEqual({
            default: BINNED_LLM,
            fallback: BINNED_LLM,
            prompts: [
                [BINNED_LLM, undefined],
                [null, BINNED_DECISION],
            ],
        });
    });

    it('keeps the links to live configs, also a decision one with the id of a binned LLM', () => {
        const { copy } = pastedTable({
            default_llm_config: LIVE_LLM,
            fallback_llm_config: BINNED_DECISION,
            prompts: {
                ask: prompt({ llm_config: LIVE_LLM }),
                judge: prompt({ kind: 'decision', decision_config: BINNED_LLM }),
            },
        });

        expect(links(copy)).toEqual({
            default: LIVE_LLM,
            fallback: BINNED_DECISION,
            prompts: [
                [LIVE_LLM, undefined],
                [null, BINNED_LLM],
            ],
        });
    });

    it.each([
        { orgDefault: 'binned', id: BINNED_LLM, follows: false },
        { orgDefault: 'live', id: LIVE_LLM, follows: true },
    ])("follows the organization's $orgDefault default: $follows", ({ id, follows }) => {
        const { copy, source } = pastedTable({ default_llm_config: null, use_default_llm_config: true }, id);

        expect(copy.use_default_llm_config).toBe(follows);
        expect(source.use_default_llm_config).toBe(true);
    });
});

describe('ClipboardService paste of a Human approval node', () => {
    function route(source: string, role: string, target: string): ConnectionModel {
        return {
            id: `${source}_${role}+${target}_python-in`,
            category: 'default',
            behavior: 'fixed',
            type: 'bezier',
            data: null,
            sourceNodeId: source,
            targetNodeId: target,
            sourcePortId: `${source}_${role}`,
            targetPortId: `${target}_python-in`,
        } as ConnectionModel;
    }

    it('pastes the route to a copied target and drops the route to a target left behind', () => {
        const flowService = TestBed.inject(FlowService);
        const clipboard = TestBed.inject(ClipboardService);
        const human = canvasNode('human-1', NodeType.HUMAN_APPROVAL, {
            node_name: 'Refund approval',
            data: { message: 'Approve the refund?', timeout_enabled: false },
        } as Partial<NodeModel>);
        const payOut = canvasNode('python-1', NodeType.PYTHON, { node_name: 'Pay out' });
        const tellCustomer = canvasNode('python-2', NodeType.PYTHON, { node_name: 'Tell the customer' });
        flowService.setFlow({
            nodes: [human, payOut, tellCustomer],
            connections: [
                route('human-1', 'human-approval-approved', 'python-1'),
                route('human-1', 'human-approval-rejected', 'python-2'),
            ],
        });
        clipboard.copy({ fNodeIds: ['human-1', 'python-1'], fConnectionIds: [], fGroupIds: [] });

        const { newNodes, newConnections } = clipboard.paste({ x: 400, y: 400 });

        const [humanCopy, payOutCopy] = newNodes;
        expect(humanCopy.id).not.toBe('human-1');
        expect(newConnections).toEqual([
            expect.objectContaining({
                sourcePortId: `${humanCopy.id}_human-approval-approved`,
                targetPortId: `${payOutCopy.id}_python-in`,
            }),
        ]);
    });
});

describe('ClipboardService paste storage grants', () => {
    function pasteAs(files: ActionCode[], ...nodes: NodeModel[]): NodeModel[] {
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Files ? files.includes(action) : true,
                    },
                },
            ],
        });
        const flowService = TestBed.inject(FlowService);
        const clipboard = TestBed.inject(ClipboardService);
        flowService.setFlow({ nodes, connections: [] });
        clipboard.copy({ fNodeIds: nodes.map((node) => node.id), fConnectionIds: [], fGroupIds: [] });
        return clipboard.paste({ x: 400, y: 400 }).newNodes;
    }

    it('turns off the storage flags of a copy that the user lacks the Files permissions for, per slot', () => {
        const python = canvasNode('python-1', NodeType.PYTHON, {
            storageGrants: { read: true, write: true, delete: true },
        });
        const table = canvasNode('cdt-1', NodeType.CLASSIFICATION_TABLE, {
            preStorageGrants: { read: true, write: false, delete: true },
            postStorageGrants: { read: false, write: true, delete: false },
        } as Partial<NodeModel>);

        const [pythonCopy, tableCopy] = pasteAs([ActionCode.Read, ActionCode.Delete], python, table);

        expect(pythonCopy.storageGrants).toEqual({ read: true, write: false, delete: true });
        expect(tableCopy).toMatchObject({
            preStorageGrants: { read: true, write: false, delete: true },
            postStorageGrants: { read: false, write: false, delete: false },
        });
    });
});

describe('ClipboardService node uuid', () => {
    it('gives each paste a new uuid, different from its source and from every other paste', () => {
        const sourceNode = mapPythonNodeToModel(livePython);
        TestBed.inject(FlowService).setFlow({ nodes: [sourceNode], connections: [] });
        const clipboard = TestBed.inject(ClipboardService);
        clipboard.copy({ fNodeIds: [sourceNode.id], fGroupIds: [], fConnectionIds: [] });

        const [first] = clipboard.paste({ x: 100, y: 100 }).newNodes;
        const [second] = clipboard.paste({ x: 300, y: 100 }).newNodes;

        expect(first.nodeUuid).toEqual(expect.any(String));
        expect([first.nodeUuid, second.nodeUuid]).not.toContain(LIVE_NODE_UUID.python);
        expect(first.nodeUuid).not.toBe(second.nodeUuid);
    });
});
