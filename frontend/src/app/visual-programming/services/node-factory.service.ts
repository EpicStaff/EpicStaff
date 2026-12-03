import { inject, Injectable } from '@angular/core';
import { CustomPythonCode, NodeType } from '@shared/models';
import { generateUuid } from '@shared/utils';

import { NewCodeDefaultsService } from '../../services/new-code-defaults.service';
import { DEFAULT_NODE_DATA } from '../core/constants/default-node-data';
import { generateNodeDisplayName } from '../core/helpers/generate-node-display-name.util';
import { generatePortsForNode } from '../core/helpers/helpers';
import { isNumberedNodeType } from '../core/helpers/node-number.util';
import { findNearestFreePosition, getCollisionBounds, snapPointToGrid } from '../core/helpers/node-placement.utils';
import { getDefaultNodeSize } from '../core/helpers/node-size.util';
import { parseMainParameters } from '../core/helpers/python-main-signature.util';
import { defaultScheduleStartDateTime, generateScheduleName } from '../core/helpers/schedule-trigger-defaults.util';
import { newNodeStorageGrants } from '../core/helpers/storage-grants.util';
import { NodeModel } from '../core/models/node.model';
import { ViewPort } from '../core/models/port.model';
import { ScheduleTriggerNodeData } from '../core/models/schedule-trigger.model';
import { FlowService } from './flow.service';
import { FlowSettingsService } from './flow-settings.service';

@Injectable({ providedIn: 'root' })
export class NodeFactoryService {
    private readonly flowService = inject(FlowService);
    private readonly flowSettings = inject(FlowSettingsService);
    private readonly newCodeDefaults = inject(NewCodeDefaultsService);

    createNode(type: NodeType, overrides?: Partial<NodeModel>): NodeModel {
        const id = generateUuid();
        const nodeData = overrides?.data ?? this.createDefaultData(type);
        const inputMap = overrides?.data ? {} : defaultInputMap(type, nodeData);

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
            input_map: inputMap,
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
     * user's zone for new schedules in this flow: the flow's own, else the account's default, else the browser's.
     * A new Python node starts with the user's own code template, else the app's.
     */
    private createDefaultData(type: NodeType): NodeModel['data'] {
        const data = DEFAULT_NODE_DATA[type]?.() ?? {};
        if (type === NodeType.PYTHON) {
            const pythonData = data as CustomPythonCode;
            return { ...pythonData, code: this.newCodeDefaults.pythonTemplate() ?? pythonData.code };
        }
        if (type === NodeType.SCHEDULE_TRIGGER) {
            return {
                ...(data as ScheduleTriggerNodeData),
                startDateTime: defaultScheduleStartDateTime(),
                timezone: this.flowSettings.newScheduleZone(),
            };
        }
        return data as NodeModel['data'];
    }
}

/** The variable path a new Input List row starts with, as the Python panel adds it: the whole `variables` root. */
const NEW_INPUT_ROW_PATH = 'variables.';

/**
 * A new Python node lists one Input List row per parameter of its starting `main()`, the rows its panel adds when
 * that code is typed: the panel only reacts to signature changes, so rows missing at creation would never appear.
 */
function defaultInputMap(type: NodeType, data: NodeModel['data']): Record<string, string> {
    if (type !== NodeType.PYTHON) return {};
    const parameterNames = parseMainParameters((data as CustomPythonCode).code)?.names ?? [];
    return Object.fromEntries(parameterNames.map((name) => [name, NEW_INPUT_ROW_PATH]));
}
