import { NodeType, toSecretNames } from '@shared/models';
import { generateUuid } from '@shared/utils';

import { toCodeSecretIds } from '../../../core/helpers/code-secret-ids.util';
import { storageGrantsFromDto } from '../../../core/helpers/storage-grants.util';
import { PythonNodeModel } from '../../../core/models/node.model';
import { PythonNode } from '../../../core/models/python-node.model';
import { mapNodeDtoMetadataToFlowNodeMetadata } from '../node-dto-metadata-to-flow-metadata.mapper';

export function mapPythonNodeToModel(pn: PythonNode): PythonNodeModel {
    const ui = mapNodeDtoMetadataToFlowNodeMetadata(pn.metadata, NodeType.PYTHON);
    return {
        id: generateUuid(),
        backendId: pn.id,
        nodeUuid: pn.uuid,
        type: NodeType.PYTHON,
        test_input: pn.test_input ?? {},
        node_name: pn.node_name,
        nodeNumber: pn.node_number ?? undefined,
        data: {
            name: pn.node_name,
            code: pn.python_code.code,
            entrypoint: pn.python_code.entrypoint,
            venv_id: pn.python_code.venv_id ?? null,
            global_kwargs: pn.python_code.global_kwargs,
            execution_timeout: pn.python_code.execution_timeout,
            secret_ids: toCodeSecretIds(pn.python_code.secrets),
            secret_names: toSecretNames(pn.python_code.secrets),
        },
        position: ui.position,
        ports: null,
        input_map: pn.input_map ?? {},
        output_variable_path: pn.output_variable_path,
        size: ui.size,
        storageGrants: storageGrantsFromDto(pn),
    };
}
