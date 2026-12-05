import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ToastService } from '../../services/notifications';
import { NodeModel } from '../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import {
    FLOW_ACTIONS_USE_WITHOUT_UPDATE,
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../utils/testing/permissions.fixture';
import { FlowReadOnlyService, TRIGGER_NODES_NEED_USE_MESSAGE } from './flow-readonly.service';
import { VisibleReferencesStore } from './visible-references.store';

function setUp({
    isPreview,
    canUpdateFlows,
    canRunFlows = true,
}: {
    isPreview: boolean;
    canUpdateFlows: boolean;
    canRunFlows?: boolean;
}) {
    const toast = { info: vi.fn() };
    TestBed.configureTestingModule({
        providers: [
            { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
            {
                provide: PermissionsService,
                useValue: {
                    can: (_resource: unknown, action: ActionCode) =>
                        action === ActionCode.Use ? canRunFlows : canUpdateFlows,
                },
            },
            { provide: ToastService, useValue: toast },
        ],
    });
    return { service: TestBed.inject(FlowReadOnlyService), toast };
}

describe('FlowReadOnlyService', () => {
    it('is editable for a user who may update flows, outside a preview', () => {
        expect(setUp({ isPreview: false, canUpdateFlows: true }).service.isReadOnly()).toBe(false);
    });

    it('is read-only for a user without Flows:Update, with a throttled message', () => {
        const { service, toast } = setUp({ isPreview: false, canUpdateFlows: false });

        service.notifyBlocked();
        service.notifyBlocked();

        expect(service.isReadOnly()).toBe(true);
        expect(toast.info).toHaveBeenCalledTimes(1);
        expect(toast.info).toHaveBeenCalledWith('You have read-only access to this flow.');
    });

    it('is read-only in a version preview whatever the permissions, with the preview message', () => {
        const { service, toast } = setUp({ isPreview: true, canUpdateFlows: true });

        service.notifyBlocked();
        service.notifyBlocked();

        expect(service.isReadOnly()).toBe(true);
        expect(toast.info).toHaveBeenCalledTimes(1);
        expect(toast.info).toHaveBeenCalledWith(
            'Preview mode is read-only. Exit preview to edit the flow',
            3000,
            'bottom-right'
        );
    });

    describe('trigger nodes', () => {
        const TRIGGER_NODE_TYPES = [NodeType.WEBHOOK_TRIGGER, NodeType.TELEGRAM_TRIGGER, NodeType.SCHEDULE_TRIGGER];
        const OTHER_NODE_TYPES = [NodeType.START, NodeType.PYTHON, NodeType.NOTE, NodeType.END];

        /** The real PermissionsService, holding exactly these Flows actions. */
        function serviceFor(isPreview: boolean, flowActions: ActionCode[]): FlowReadOnlyService {
            TestBed.configureTestingModule({
                providers: [provideHttpClient(), { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview }],
            });
            grantPermissions({ [ResourceCode.Flows]: flowActions });
            return TestBed.inject(FlowReadOnlyService);
        }

        describe.each([
            {
                user: 'may update and run flows',
                isPreview: false,
                flowActions: FLOW_ACTIONS_WITH_USE,
                triggerReadOnly: false,
                otherReadOnly: false,
            },
            {
                user: 'may update but not run flows',
                isPreview: false,
                flowActions: FLOW_ACTIONS_WITHOUT_USE,
                triggerReadOnly: true,
                otherReadOnly: false,
            },
            {
                user: 'may run but not update flows',
                isPreview: false,
                flowActions: FLOW_ACTIONS_USE_WITHOUT_UPDATE,
                triggerReadOnly: true,
                otherReadOnly: true,
            },
            {
                user: 'may update and run flows, in a version preview',
                isPreview: true,
                flowActions: FLOW_ACTIONS_WITH_USE,
                triggerReadOnly: true,
                otherReadOnly: true,
            },
        ])('for a user who $user', ({ isPreview, flowActions, triggerReadOnly, otherReadOnly }) => {
            it.each(TRIGGER_NODE_TYPES)(`a %s node is read-only: ${triggerReadOnly}`, (type) => {
                const service = serviceFor(isPreview, flowActions);

                expect(service.isNodeTypeReadOnly(type)).toBe(triggerReadOnly);
                expect(service.canEditTriggerNodes()).toBe(!triggerReadOnly);
            });

            it.each(OTHER_NODE_TYPES)(`a %s node is read-only: ${otherReadOnly}`, (type) => {
                expect(serviceFor(isPreview, flowActions).isNodeTypeReadOnly(type)).toBe(otherReadOnly);
            });
        });

        it('explains a blocked trigger node with the Use message (throttled), and nothing for an editable node', () => {
            const { service, toast } = setUp({ isPreview: false, canUpdateFlows: true, canRunFlows: false });

            service.notifyNodeTypeBlocked(NodeType.PYTHON);
            service.notifyNodeTypeBlocked(NodeType.WEBHOOK_TRIGGER);
            service.notifyNodeTypeBlocked(NodeType.TELEGRAM_TRIGGER);

            expect(toast.info).toHaveBeenCalledTimes(1);
            expect(toast.info).toHaveBeenCalledWith(TRIGGER_NODES_NEED_USE_MESSAGE);
        });

        it('explains a blocked node in a read-only editor with the read-only message', () => {
            const { service, toast } = setUp({ isPreview: false, canUpdateFlows: false, canRunFlows: true });

            service.notifyNodeTypeBlocked(NodeType.WEBHOOK_TRIGGER);

            expect(toast.info).toHaveBeenCalledWith('You have read-only access to this flow.');
        });
    });

    describe('the open flow', () => {
        /** The real PermissionsService holding exactly `roleActions` on flows, with `openFlowActions` on the open flow. */
        function serviceForOpenFlow(
            roleActions: ActionCode[],
            openFlowActions: ActionCode[] | undefined
        ): FlowReadOnlyService {
            TestBed.configureTestingModule({
                providers: [provideHttpClient(), { provide: FLOW_EDITOR_PREVIEW, useValue: false }],
            });
            grantPermissions({ [ResourceCode.Flows]: roleActions });
            const service = TestBed.inject(FlowReadOnlyService);
            service.bindOpenFlow(signal({ entity_actions_allowed: openFlowActions }));
            return service;
        }

        it.each([
            { flow: 'allows only View', role: FLOW_ACTIONS_WITH_USE, open: [ActionCode.Read], readOnly: true },
            {
                flow: 'allows Edit while the role does not',
                role: [ActionCode.Read],
                open: [ActionCode.Read, ActionCode.Update],
                readOnly: false,
            },
            { flow: 'says nothing (the role decides)', role: [ActionCode.Read], open: undefined, readOnly: true },
        ])('is read-only when the open flow $flow: $readOnly', ({ role, open, readOnly }) => {
            expect(serviceForOpenFlow(role, open).isReadOnly()).toBe(readOnly);
        });

        it.each([
            { flow: 'allows Edit and Run', open: [ActionCode.Read, ActionCode.Update, ActionCode.Use], canEdit: true },
            { flow: 'allows Edit but not Run', open: [ActionCode.Read, ActionCode.Update], canEdit: false },
        ])('trigger nodes may be changed when the open flow $flow: $canEdit', ({ open, canEdit }) => {
            // The role grants every flow action: only the open flow's own actions count.
            const service = serviceForOpenFlow(FLOW_ACTIONS_WITH_USE, open);

            expect(service.canEditTriggerNodes()).toBe(canEdit);
            expect(service.isNodeTypeReadOnly(NodeType.WEBHOOK_TRIGGER)).toBe(!canEdit);
        });

        it.each([NodeType.FILE_EXTRACTOR, NodeType.AUDIO_TO_TEXT])(
            'a %s node is editable without any Files permission',
            (type) => {
                expect(serviceForOpenFlow([], FLOW_ACTIONS_WITH_USE).isNodeTypeReadOnly(type)).toBe(false);
            }
        );
    });

    describe('Python code that reads secrets', () => {
        const USABLE_SECRET_IDS = new Set([7]);

        it.each([
            { secretIds: [7], locked: false },
            { secretIds: [7, 8], locked: true },
            { secretIds: [8], locked: true },
            { secretIds: [], locked: false },
            // A secret the user can't see reads as null.
            { secretIds: [7, null], locked: true },
        ])('is locked for secret ids $secretIds when only secret 7 may be used: $locked', ({ secretIds, locked }) => {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                    {
                        provide: SecretsStorageService,
                        useValue: { canUseSecret: (secretId: number) => USABLE_SECRET_IDS.has(secretId) },
                    },
                ],
            });
            grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });

            expect(TestBed.inject(FlowReadOnlyService).isSecretCodeLocked(secretIds)).toBe(locked);
        });
    });

    describe('nodes referencing items the user cannot see', () => {
        // What the canvas loaded: agent 2, flow 5 and collection 8 are visible; 9 of each kind is not listed.
        const LISTED = { agents: [2], flows: [5], collections: [8] };

        /** The service with the real store; `listsLoaded: false` leaves the list requests unanswered. */
        function serviceWithLists(listsLoaded: boolean): FlowReadOnlyService {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    provideHttpClientTesting(),
                    { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                    { provide: SecretsStorageService, useValue: { canUseSecret: () => true } },
                ],
            });
            TestBed.inject(VisibleReferencesStore).load();
            if (listsLoaded) {
                const http = TestBed.inject(HttpTestingController);
                const results = (ids: number[]) => ({
                    count: ids.length,
                    next: null,
                    previous: null,
                    results: ids.map((id) => ({ id })),
                });
                http.expectOne((request) => request.url.endsWith('/agent-definitions/')).flush(results(LISTED.agents));
                http.expectOne((request) => request.url.endsWith('/graph-light/')).flush(results(LISTED.flows));
                http.expectOne((request) => request.url.endsWith('/source-collections/')).flush(
                    LISTED.collections.map((collection_id) => ({ collection_id }))
                );
            }
            return TestBed.inject(FlowReadOnlyService);
        }

        const subflowNode = (flowId: number, flowName?: string): NodeModel =>
            ({
                type: NodeType.SUBGRAPH,
                data: { id: flowId },
                ...(flowName ? { referenceNames: { subgraph: flowName } } : {}),
            }) as unknown as NodeModel;
        const agentNode = (
            agentId: number,
            agentName?: string,
            knowledge: { collection: number; reference_names?: { collection: string } }[] = []
        ): NodeModel =>
            ({
                type: NodeType.AGENT,
                data: {
                    agent_definition: agentId,
                    inline_surface: { python_tools: [], mcp_tools: [], storage_items: [], knowledge },
                },
                ...(agentName ? { referenceNames: { agent_definition: agentName } } : {}),
            }) as unknown as NodeModel;
        const retrieverNode = (collectionId: number, collectionName?: string): NodeModel =>
            ({
                type: NodeType.KNOWLEDGE_RETRIEVER,
                data: { source_collection: collectionId },
                ...(collectionName ? { referenceNames: { source_collection: collectionName } } : {}),
            }) as unknown as NodeModel;

        it.each([
            // A node made in this session (an extracted subflow, an agent created after the canvas opened) has no names.
            { node: 'a subflow made by extract, its flow not listed', make: () => subflowNode(42), locked: false },
            {
                node: 'a loaded subflow named, its flow not listed',
                make: () => subflowNode(9, 'Payroll'),
                locked: true,
            },
            { node: 'a loaded subflow named, its flow listed', make: () => subflowNode(5, 'Reports'), locked: false },
            { node: 'an agent node with an unnamed new agent', make: () => agentNode(43), locked: false },
            { node: 'an agent node naming an unlisted agent', make: () => agentNode(9, 'Payroll'), locked: true },
            {
                node: 'an agent node with an inline collection named and unlisted',
                make: () => agentNode(2, 'Researcher', [{ collection: 9, reference_names: { collection: 'HR' } }]),
                locked: true,
            },
            {
                node: 'an agent node with an inline collection added in this session',
                make: () => agentNode(2, 'Researcher', [{ collection: 44 }]),
                locked: false,
            },
            { node: 'a retriever naming an unlisted collection', make: () => retrieverNode(9, 'HR'), locked: true },
            { node: 'a retriever with a new collection', make: () => retrieverNode(45), locked: false },
        ])('$node: may not be copied or moved: $locked', ({ make, locked }) => {
            const service = serviceWithLists(true);

            expect([service.holdsHiddenReference(make()), service.isNodeMoveLocked(make())]).toEqual([locked, locked]);
        });

        it('locks nothing while the lists are not loaded: the backend refuses a hidden reference on save', () => {
            const service = serviceWithLists(false);

            expect(
                [subflowNode(9, 'Payroll'), agentNode(9, 'Payroll'), retrieverNode(9, 'HR')].map((node) =>
                    service.isNodeMoveLocked(node)
                )
            ).toEqual([false, false, false]);
        });

        it('says a node held back only by rows of files the user cannot see may not be moved, not that it may not be copied', () => {
            const service = serviceWithLists(true);
            const hiddenFileRow = { storage_file: null, reference_names: { storage_file: 'payroll.xlsx' } };
            const withHiddenFile = { ...retrieverNode(8, 'Docs'), storageAccessList: [hiddenFileRow] } as NodeModel;

            expect(service.moveLockedMessage([withHiddenFile, agentNode(9, 'Payroll')], 'unpacked')).toBe(
                "1 node was not unpacked. Nodes that reference items you can't see can't be copied or moved. " +
                    "1 node was not unpacked. Nodes with access to files you can't see can't be moved."
            );
        });
    });
});
