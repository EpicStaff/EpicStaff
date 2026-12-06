import { NodeType } from '@shared/models';
import { generateUuid } from '@shared/utils';

import { SubGraphNodeModel } from '../../../core/models/node.model';
import { SubGraphNode } from '../../../core/models/subgraph-node.model';
import { mapNodeDtoMetadataToFlowNodeMetadata } from '../node-dto-metadata-to-flow-metadata.mapper';

export function mapSubGraphNodeToModel(sn: SubGraphNode): SubGraphNodeModel {
    const ui = mapNodeDtoMetadataToFlowNodeMetadata(sn.metadata, NodeType.SUBGRAPH);
    // The node's own `subgraph` is the reference: the detail of a flow the user can't see carries no id, and the id
    // saved back must be the one the node holds, so an unchanged reference is kept.
    const subgraphDetail = sn.subgraph_detail
        ? { ...sn.subgraph_detail, id: sn.subgraph as number }
        : {
              // A deleted subgraph keeps its null id (saved back as null); the loader flags the node isBlocked.
              id: sn.subgraph as number,
              uuid: '',
              name: sn.node_name,
              description: '',
              tags: [],
          };
    return {
        id: generateUuid(),
        backendId: sn.id,
        nodeUuid: sn.uuid,
        type: NodeType.SUBGRAPH,
        node_name: sn.node_name,
        nodeNumber: sn.node_number ?? undefined,
        data: subgraphDetail,
        position: ui.position,
        ports: null,
        input_map: sn.input_map ?? {},
        output_variable_path: sn.output_variable_path,
        separate_session: sn.separate_session ?? false,
        size: ui.size,
        isBlocked: false,
        referenceNames: sn.reference_names,
    };
}
