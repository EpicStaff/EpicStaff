import { ConnectionModel } from './connection.model';
import { FlowFilePermission } from './flow-files.model';
import { NodeModel } from './node.model';

export interface FlowModel {
    nodes: NodeModel[];
    connections: ConnectionModel[];
    /** The flow's Flow files: the files and folders its nodes may use, with the actions. */
    storageFilePermissions: FlowFilePermission[];
}
