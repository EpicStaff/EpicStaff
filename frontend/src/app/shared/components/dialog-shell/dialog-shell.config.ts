import { DialogConfig } from '@angular/cdk/dialog';

export const DIALOG_SHELL_WIDTH = '560px';

/** Same limit as in dialog-shell.component.scss. */
export const DIALOG_SHELL_MAX_HEIGHT = 'calc(100vh - 80px)';

export const DIALOG_SHELL_MAX_WIDTH = 'calc(100vw - 32px)';

export type DialogShellOpenConfig = Required<
    Pick<DialogConfig, 'width' | 'maxWidth' | 'maxHeight' | 'ariaModal' | 'ariaLabelledBy'>
>;

// Unique per dialog, so stacked dialogs are each labelled by their own title.
let nextTitleId = 0;

/**
 * Caller settings win; override the size only with a reason.
 * `T` stays the caller's own type: a full `DialogConfig` default would type `providers` for an unknown `DialogRef`.
 */
export function dialogShellConfig<T extends DialogConfig<unknown, never> = Record<never, never>>(
    config: T = {} as T
): DialogShellOpenConfig & Omit<T, keyof DialogShellOpenConfig> {
    // `??` after the spread: a key passed as `undefined` keeps the default.
    return {
        ...config,
        width: config.width ?? DIALOG_SHELL_WIDTH,
        maxWidth: config.maxWidth ?? DIALOG_SHELL_MAX_WIDTH,
        maxHeight: config.maxHeight ?? DIALOG_SHELL_MAX_HEIGHT,
        ariaModal: config.ariaModal ?? true,
        ariaLabelledBy: config.ariaLabelledBy ?? `dialog-shell-title-${nextTitleId++}`,
    };
}
