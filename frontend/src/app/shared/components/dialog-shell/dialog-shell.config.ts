import { DialogConfig } from '@angular/cdk/dialog';

export const DIALOG_SHELL_WIDTH = '560px';

/** Same limit as in dialog-shell.component.scss. */
export const DIALOG_SHELL_MAX_HEIGHT = 'calc(100vh - 80px)';

export const DIALOG_SHELL_MAX_WIDTH = 'calc(100vw - 32px)';

/** A large dialog keeps 40px from every edge of the screen. The height is repeated in dialog-shell.component.scss. */
export const LARGE_DIALOG_SHELL_WIDTH = 'calc(100vw - 80px)';
export const LARGE_DIALOG_SHELL_HEIGHT = 'calc(100vh - 80px)';

export type DialogShellOpenConfig = Required<
    Pick<DialogConfig, 'width' | 'maxWidth' | 'maxHeight' | 'ariaModal' | 'ariaLabelledBy'>
>;

export type LargeDialogShellOpenConfig = DialogShellOpenConfig & Required<Pick<DialogConfig, 'height'>>;

type DialogShellSize = Pick<DialogShellOpenConfig, 'width' | 'maxWidth' | 'maxHeight'>;

// Unique per dialog, so stacked dialogs are each labelled by their own title.
let nextTitleId = 0;

/**
 * Opens a medium or small dialog. Caller settings win; override the size only with a reason.
 * `T` stays the caller's own type: a full `DialogConfig` default would type `providers` for an unknown `DialogRef`.
 */
export function dialogShellConfig<T extends DialogConfig<unknown, never> = Record<never, never>>(
    config: T = {} as T
): DialogShellOpenConfig & Omit<T, keyof DialogShellOpenConfig> {
    return withShellDefaults(config, {
        width: DIALOG_SHELL_WIDTH,
        maxWidth: DIALOG_SHELL_MAX_WIDTH,
        maxHeight: DIALOG_SHELL_MAX_HEIGHT,
    });
}

/**
 * Opens a large dialog, whose shell has `size="large"`. Caller settings win, as in `dialogShellConfig()`.
 * `maxWidth` is set because the CDK default (80vw) would clamp the width.
 */
export function largeDialogShellConfig<T extends DialogConfig<unknown, never> = Record<never, never>>(
    config: T = {} as T
): LargeDialogShellOpenConfig & Omit<T, keyof DialogShellOpenConfig> {
    return {
        ...withShellDefaults(config, {
            width: LARGE_DIALOG_SHELL_WIDTH,
            maxWidth: LARGE_DIALOG_SHELL_WIDTH,
            maxHeight: LARGE_DIALOG_SHELL_HEIGHT,
        }),
        height: config.height ?? LARGE_DIALOG_SHELL_HEIGHT,
    };
}

function withShellDefaults<T extends DialogConfig<unknown, never>>(
    config: T,
    size: DialogShellSize
): DialogShellOpenConfig & Omit<T, keyof DialogShellOpenConfig> {
    // `??` after the spread: a key passed as `undefined` keeps the default.
    return {
        ...config,
        width: config.width ?? size.width,
        maxWidth: config.maxWidth ?? size.maxWidth,
        maxHeight: config.maxHeight ?? size.maxHeight,
        ariaModal: config.ariaModal ?? true,
        ariaLabelledBy: config.ariaLabelledBy ?? `dialog-shell-title-${nextTitleId++}`,
    };
}
