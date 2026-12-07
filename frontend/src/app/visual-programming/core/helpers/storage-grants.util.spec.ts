import { ActionCode, NodeType, ResourceCode } from '@shared/models';

import { ClassificationDecisionTableNodeModel, NodeModel } from '../models/node.model';
import { StorageGrants } from '../models/storage-grants.model';
import {
    canEditStorageGrant,
    canSetStorageGrant,
    capNodeStorageGrants,
    capStorageGrants,
    FILES_READ_LOCK_MESSAGE,
    filesReadLockOf,
    newNodeStorageGrants,
    PermissionCheck,
    STORAGE_GRANT_LOCK_SAVE_FIRST_MESSAGE,
    storageGrantLockOf,
    storageGrantsFromDto,
    toggleStorageGrant,
} from './storage-grants.util';

const NONE: StorageGrants = { read: false, write: false, delete: false };
const ALL: StorageGrants = { read: true, write: true, delete: true };

/** A role that holds exactly these Files actions. */
function roleWith(...actions: ActionCode[]): PermissionCheck {
    return (resource, action) => resource === ResourceCode.Files && actions.includes(action);
}

const loaded = (): boolean => true;

describe('storage grants', () => {
    it('lets a role tick a box only with the Files permission behind it, and always untick', () => {
        expect(canSetStorageGrant('read', roleWith(ActionCode.Read))).toBe(true);
        expect(canSetStorageGrant('write', roleWith(ActionCode.Create, ActionCode.Update))).toBe(true);
        expect(canSetStorageGrant('write', roleWith(ActionCode.Create))).toBe(false);
        expect(canSetStorageGrant('delete', roleWith(ActionCode.Read, ActionCode.Update))).toBe(false);

        const readOnly = roleWith(ActionCode.Read);
        expect(canEditStorageGrant(NONE, 'read', readOnly)).toBe(true);
        expect(canEditStorageGrant(NONE, 'delete', readOnly)).toBe(false);
        expect(canEditStorageGrant(undefined, 'delete', readOnly)).toBe(false);
        expect(canEditStorageGrant(ALL, 'delete', roleWith())).toBe(true);
    });

    it('locks a node whose ticked boxes need permissions the role lacks', () => {
        const readCreateUpdate = roleWith(ActionCode.Read, ActionCode.Create, ActionCode.Update);

        expect(storageGrantLockOf(ALL, roleWith(ActionCode.Read, ActionCode.Update), loaded)).toContain(
            'Files: Create, Files: Delete'
        );
        expect(storageGrantLockOf({ read: true, write: true, delete: false }, readCreateUpdate, loaded)).toBeNull();
        expect(storageGrantLockOf(undefined, roleWith(), loaded)).toBeNull();
        expect(storageGrantLockOf(ALL, roleWith(), () => false)).toBeNull();
        // The saved boxes lock while the canvas differs from them: save first.
        expect(storageGrantLockOf(ALL, readCreateUpdate, loaded, { read: true, write: true, delete: false })).toBe(
            STORAGE_GRANT_LOCK_SAVE_FIRST_MESSAGE
        );
        expect(
            storageGrantLockOf({ read: true, write: true, delete: false }, readCreateUpdate, loaded, NONE)
        ).toBeNull();
    });

    it('locks the file-reading nodes for a role without Files: Read', () => {
        expect(filesReadLockOf(NodeType.FILE_EXTRACTOR, roleWith(ActionCode.Create), loaded)).toBe(
            FILES_READ_LOCK_MESSAGE
        );
        expect(filesReadLockOf(NodeType.AUDIO_TO_TEXT, roleWith(ActionCode.Create), loaded)).toBe(
            FILES_READ_LOCK_MESSAGE
        );
        expect(filesReadLockOf(NodeType.AUDIO_TO_TEXT, roleWith(ActionCode.Read), loaded)).toBeNull();
        expect(filesReadLockOf(NodeType.PYTHON, roleWith(), loaded)).toBeNull();
        expect(filesReadLockOf(NodeType.FILE_EXTRACTOR, roleWith(), () => false)).toBeNull();
    });

    it('caps grants to what the role holds, never turning a flag on, in both slots of a classification table', () => {
        expect(
            capStorageGrants({ read: false, write: true, delete: true }, roleWith(ActionCode.Read, ActionCode.Delete))
        ).toEqual({ read: false, write: false, delete: true });
        expect(capStorageGrants(undefined, roleWith())).toBeUndefined();

        const table = {
            id: 'cdt',
            type: NodeType.CLASSIFICATION_TABLE,
            preStorageGrants: ALL,
            postStorageGrants: { read: true, write: false, delete: false },
        } as unknown as NodeModel;
        const capped = capNodeStorageGrants(table, roleWith(ActionCode.Read)) as ClassificationDecisionTableNodeModel;

        expect(capped.preStorageGrants).toEqual({ read: true, write: false, delete: false });
        expect(capped.postStorageGrants).toEqual({ read: true, write: false, delete: false });
    });

    it('starts the boxes of a node that holds no grants yet from every box false when one is ticked', () => {
        expect(toggleStorageGrant(undefined, 'read', true)).toEqual({ read: true, write: false, delete: false });
    });

    it('starts new nodes with no file access', () => {
        expect(newNodeStorageGrants(NodeType.PYTHON)).toEqual({ storageGrants: NONE });
        expect(newNodeStorageGrants(NodeType.CLASSIFICATION_TABLE)).toEqual({
            preStorageGrants: NONE,
            postStorageGrants: NONE,
        });
        expect(newNodeStorageGrants(NodeType.FILE_EXTRACTOR)).toEqual({});
    });

    it('reads the grant columns the server sends, the pre slot from its prefixed columns', () => {
        expect(
            storageGrantsFromDto({ storage_grant_read: true, storage_grant_write: false, storage_grant_delete: true })
        ).toEqual({ read: true, write: false, delete: true });
        expect(
            storageGrantsFromDto(
                { pre_storage_grant_read: false, pre_storage_grant_write: true, pre_storage_grant_delete: false },
                'pre'
            )
        ).toEqual({ read: false, write: true, delete: false });
        expect(storageGrantsFromDto({})).toBeUndefined();
    });
});
