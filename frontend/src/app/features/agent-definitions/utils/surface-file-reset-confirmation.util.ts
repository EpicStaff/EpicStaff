import { ConfirmationDialogData, MachineFileAccessReset } from '@shared/components';
import { escapeHtml, joinLabels } from '@shared/utils';

/**
 * The question before a surface's file access row is reset to its folder. It tells only this surface's own change:
 * a surface reaches agents in many flows, some of them hidden from the reader.
 */
export function buildSurfaceFileResetDialog(reset: MachineFileAccessReset): ConfirmationDialogData {
    const item = escapeHtml(reset.itemName);
    const dialog: Pick<ConfirmationDialogData, 'confirmText' | 'cancelText' | 'type'> = {
        confirmText: 'Reset',
        cancelText: 'Cancel',
        type: 'warning',
    };
    if (reset.folderPath === null) {
        return {
            ...dialog,
            title: `Reset ${reset.itemName}?`,
            message: `${item} will take its access from a folder you can't see in this surface.`,
        };
    }
    const sentences = [
        ...(reset.gained.length
            ? [`${item} will take ${joinLabels(reset.gained)} from ${escapeHtml(reset.folderPath)} in this surface.`]
            : []),
        ...(reset.lost.length ? [`${item} will lose ${joinLabels(reset.lost)} in this surface.`] : []),
        ...(reset.cleared.length ? [`${item} will no longer deny ${joinLabels(reset.cleared)} in this surface.`] : []),
    ];
    return { ...dialog, title: `Reset ${reset.itemName} to ${reset.folderPath}?`, message: sentences.join(' ') };
}
