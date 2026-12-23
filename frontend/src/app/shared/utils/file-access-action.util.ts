/** Whether a file access action exists on an item: List exists only on folders, as storage never lists a single file. */
export function fileAccessActionApplies(action: string, isFolder: boolean): boolean {
    return action !== 'list' || isFolder;
}
