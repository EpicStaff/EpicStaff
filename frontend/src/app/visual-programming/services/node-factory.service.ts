import { inject, Injectable } from '@angular/core';
import { NodeType } from '@shared/models';
import { DefaultModelsStorageService } from '@shared/services';
import { generateUuid } from '@shared/utils';
import { map, Observable, of } from 'rxjs';

import { DEFAULT_NODE_DATA } from '../core/constants/default-node-data';
import { newCdtDefaultLlmFields } from '../core/helpers/cdt-default-llm.util';
import { generateNodeDisplayName } from '../core/helpers/generate-node-display-name.util';
import { generatePortsForNode } from '../core/helpers/helpers';
import { isNumberedNodeType } from '../core/helpers/node-number.util';
import { findNearestFreePosition, getCollisionBounds, snapPointToGrid } from '../core/helpers/node-placement.utils';
import { getDefaultNodeSize } from '../core/helpers/node-size.util';
import { orgDefaultConfigIdWhenLoaded } from '../core/helpers/org-default-models.util';
import { defaultScheduleStartDateTime, generateScheduleName } from '../core/helpers/schedule-trigger-defaults.util';
import { newNodeStorageGrants } from '../core/helpers/storage-grants.util';
import { ClassificationDecisionTableNodeModel, NodeModel } from '../core/models/node.model';
import { ViewPort } from '../core/models/port.model';
import { ScheduleTriggerNodeData } from '../core/models/schedule-trigger.model';
import { FlowService } from './flow.service';
import { FlowSettingsService } from './flow-settings.service';

/** What a new node starts with that has to be loaded first; `whenReadyToCreate` emits it for `createNode`. */
export interface NodeCreationDefaults {
    /**
     * A classification decision table: the organization's default config for it, null when there is none or the
     * defaults failed to load. Absent for every other type, and for a table it means none.
     */
    cdtOrgDefaultConfigId?: number | null;
}

@Injectable({ providedIn: 'root' })
export class NodeFactoryService {
    private readonly flowService = inject(FlowService);
    private readonly flowSettings = inject(FlowSettingsService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);

    /**
     * Emits once the data a new node of `type` starts with is known: at once (synchronously) for most types; for a
     * classification decision table only after the organization's defaults have loaded, so whether it starts on
     * "Use Default" never depends on how fast the flow page's defaults request returns.
     * Pass the emission to `createNode`. It carries the loaded default rather than leaving `createNode` to read the
     * cache again: a newer load (the flow page forces one) can empty the cache in between.
     */
    whenReadyToCreate(type: NodeType): Observable<NodeCreationDefaults> {
        if (type !== NodeType.CLASSIFICATION_TABLE) return of({});
        return orgDefaultConfigIdWhenLoaded(this.defaultModelsStorage, 'cdt_llm_config').pipe(
            map((cdtOrgDefaultConfigId) => ({ cdtOrgDefaultConfigId }))
        );
    }

    createNode(type: NodeType, overrides?: Partial<NodeModel>, defaults: NodeCreationDefaults = {}): NodeModel {
        const id = generateUuid();
        const nodeData = overrides?.data ?? this.createDefaultData(type, defaults);

        const size = getDefaultNodeSize(type, nodeData);
        const ports: ViewPort[] = type === NodeType.NOTE ? [] : generatePortsForNode(id, type, nodeData);
        const nodeNumber = isNumberedNodeType(type) ? this.flowService.getNextNodeNumber() : undefined;
        const nodeName =
            type === NodeType.SCHEDULE_TRIGGER && !overrides?.data
                ? generateScheduleName(nodeData as ScheduleTriggerNodeData)
                : generateNodeDisplayName(type);
        const snappedPosition = snapPointToGrid(overrides?.position ?? { x: 0, y: 0 });

        return {
            id,
            backendId: null,
            ports,
            type: type as NodeModel['type'],
            node_name: nodeName,
            nodeNumber,
            data: nodeData,
            input_map: {},
            output_variable_path: null,
            size,
            ...newNodeStorageGrants(type),
            ...overrides,
            // A created node is always a new identity, whatever the overrides carry.
            nodeUuid: generateUuid(),
            position: findNearestFreePosition(
                snappedPosition,
                getCollisionBounds({ type: type as NodeModel['type'], size, data: nodeData }),
                this.flowService.nodes()
            ),
        } as NodeModel;
    }

    /**
     * A new schedule already proposes its first run, the one its panel would offer, so the canvas shows
     * the schedule's name ("Once on … at …") before the panel is ever opened. It stays inactive, and runs in the
     * zone for new schedules in this flow: the flow's own, else the browser's.
     * A new classification decision table follows the organization's default LLM when `defaults` names one
     * (see `whenReadyToCreate`).
     */
    private createDefaultData(type: NodeType, defaults: NodeCreationDefaults): NodeModel['data'] {
        const data = DEFAULT_NODE_DATA[type]?.() ?? {};
        if (type === NodeType.SCHEDULE_TRIGGER) {
            return {
                ...(data as ScheduleTriggerNodeData),
                startDateTime: defaultScheduleStartDateTime(),
                timezone: this.flowSettings.newScheduleZone(),
            };
        }
        if (type === NodeType.CLASSIFICATION_TABLE) {
            const tableData = data as ClassificationDecisionTableNodeModel['data'];
            const orgDefaultConfigId = defaults.cdtOrgDefaultConfigId ?? null;
            return { ...tableData, table: { ...tableData.table, ...newCdtDefaultLlmFields(orgDefaultConfigId) } };
        }
        return data as NodeModel['data'];
    }
}
