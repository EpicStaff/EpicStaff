import { NodeType } from '@shared/models';
import { generateUuid } from '@shared/utils';

import { getDefaultNodeSize } from '../../../core/helpers/node-size.util';
import { GetHumanApprovalNodeRequest, HumanApprovalNodeData } from '../../../core/models/human-approval-node.model';
import { HumanApprovalNodeModel } from '../../../core/models/node.model';
import { mapNodeDtoMetadataToFlowNodeMetadata } from '../node-dto-metadata-to-flow-metadata.mapper';

/** The routes become canvas connections later, once every node exists (`human-approval-connections.mapper.ts`). */
export function mapHumanApprovalNodeToModel(dto: GetHumanApprovalNodeRequest): HumanApprovalNodeModel {
    const ui = mapNodeDtoMetadataToFlowNodeMetadata(dto.metadata, NodeType.HUMAN_APPROVAL);
    const data: HumanApprovalNodeData = {
        message: dto.message ?? '',
        approver_user_ids: dto.approver_user_ids ?? [],
        approvers: dto.approvers ?? [],
        has_active_approvers: dto.has_active_approvers,
        response_type: dto.response_type ?? 'boolean',
        choices: dto.choices ?? [],
        allow_multiple_choices: dto.allow_multiple_choices ?? false,
        allow_other_answer: dto.allow_other_answer ?? false,
        timeout_enabled: dto.timeout_enabled ?? false,
        timeout_seconds: dto.timeout_seconds ?? null,
    };
    return {
        id: generateUuid(),
        backendId: dto.id,
        nodeUuid: dto.uuid,
        type: NodeType.HUMAN_APPROVAL,
        node_name: dto.node_name,
        nodeNumber: dto.node_number ?? undefined,
        data,
        position: ui.position,
        ports: null,
        input_map: dto.input_map ?? {},
        output_variable_path: dto.output_variable_path ?? null,
        // The height follows the outputs the node has.
        size: getDefaultNodeSize(NodeType.HUMAN_APPROVAL, data),
    };
}
