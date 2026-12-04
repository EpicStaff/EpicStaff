import { ResourceCode } from '@shared/models';

import { PermTriState } from './surface.model';

export type SurfaceTabId = ResourceCode.Tools | ResourceCode.Files | ResourceCode.KnowledgeSources;

export function getFirstAvailableSurfaceTab(canRead: (resource: ResourceCode) => boolean): SurfaceTabId | null {
    if (canRead(ResourceCode.Tools)) return ResourceCode.Tools;
    if (canRead(ResourceCode.Files)) return ResourceCode.Files;
    if (canRead(ResourceCode.KnowledgeSources)) return ResourceCode.KnowledgeSources;
    return null;
}

/** A python tool variable a connection sets: its `user_input` and `mixed` ones. */
export interface ToolSettingVariable {
    name: string;
    type: string;
    description: string;
    /** `user_input`: only the connection sets it; `mixed`: the agent may override it. */
    inputType: 'user_input' | 'mixed';
    /** The connection must set it: required, and the tool gives no default. */
    mustBeSet: boolean;
}

export interface SurfaceToolOption {
    id: number;
    name: string;
    description: string;
    kind: 'python' | 'mcp';
    built_in?: boolean;
    /** Python tools only. */
    settingVariables?: ToolSettingVariable[];
}

/** The variables of a python tool that a connection sets, read from the API's untyped `variables`. */
export function toolSettingVariables(variables: readonly unknown[] | undefined): ToolSettingVariable[] {
    const result: ToolSettingVariable[] = [];
    for (const variable of variables ?? []) {
        if (typeof variable !== 'object' || variable === null) continue;
        const raw = variable as Record<string, unknown>;
        const inputType = raw['input_type'];
        if ((inputType !== 'user_input' && inputType !== 'mixed') || typeof raw['name'] !== 'string') continue;
        const defaultValue = raw['default_value'];
        result.push({
            name: raw['name'],
            type: typeof raw['type'] === 'string' ? raw['type'] : 'string',
            description: typeof raw['description'] === 'string' ? raw['description'] : '',
            inputType,
            mustBeSet:
                inputType === 'user_input' &&
                raw['required'] === true &&
                (defaultValue === null || defaultValue === undefined),
        });
    }
    return result;
}

/** The settings a connection must set and has not; the backend refuses to save it until they are set. */
export function missingConnectionSettings(
    variables: readonly ToolSettingVariable[],
    settings: Readonly<Record<string, unknown>> | undefined
): string[] {
    return variables
        .filter((variable) => variable.mustBeSet)
        .map((variable) => variable.name)
        .filter((name) => {
            const value = settings?.[name];
            return value === null || value === undefined || value === '';
        });
}

export interface SurfaceCollectionOption {
    id: number;
    name: string;
}

export interface SurfaceFilePerms {
    list: PermTriState;
    view: PermTriState;
    edit: PermTriState;
    delete: PermTriState;
}

export interface SurfaceFileRow {
    id: number;
    type: 'file' | 'folder';
    name: string;
    path: string;
    perms: SurfaceFilePerms;
}

export interface SurfaceFileFolderRow {
    kind: 'folder';
    path: string;
    name: string;
    depth: number;
    expanded: boolean;
    hasChildren: boolean;
    // Present ⇒ this folder is a saved surface entry (own id + perms, editable, removable).
    // Absent ⇒ structural-only parent auto-created to nest a child (no perms, no remove).
    row?: SurfaceFileRow;
}

export interface SurfaceFileItemRow {
    kind: 'file';
    row: SurfaceFileRow;
    depth: number;
}

export type SurfaceFileDisplayRow = SurfaceFileFolderRow | SurfaceFileItemRow;

export interface SurfaceFileStats {
    folders: number;
    files: number;
}

export const SURFACE_FILE_PERM_COLUMNS: { key: keyof SurfaceFilePerms; label: string; icon: string }[] = [
    { key: 'list', label: 'List', icon: 'list' },
    { key: 'view', label: 'View', icon: 'eye' },
    { key: 'edit', label: 'Edit', icon: 'edit' },
    { key: 'delete', label: 'Delete', icon: 'trash' },
];

export function nextPermState(current: PermTriState): PermTriState {
    if (current === 'unset') return 'allow';
    if (current === 'allow') return 'deny';
    return 'unset';
}
