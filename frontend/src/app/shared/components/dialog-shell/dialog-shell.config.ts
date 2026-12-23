import { DialogConfig } from '@angular/cdk/dialog';

export const DIALOG_SHELL_WIDTH = '560px';

/** Same limit as in dialog-shell.component.scss. */
export const DIALOG_SHELL_MAX_HEIGHT = 'calc(100vh - 80px)';

export const DIALOG_SHELL_MAX_WIDTH = 'calc(100vw - 32px)';

/** The height is repeated in dialog-shell.component.scss. */
export const LARGE_DIALOG_SHELL_WIDTH = 'calc(100vw - 80px)';
export const LARGE_DIALOG_SHELL_HEIGHT = 'calc(100vh - 80px)';

export type DialogShellOpenConfig = Required<
    Pick<DialogConfig, 'width' | 'maxWidth' | 'maxHeight' | 'ariaModal' | 'ariaLabelledBy'>
>;

export type LargeDialogShellOpenConfig = DialogShellOpenConfig & Required<Pick<DialogConfig, 'height'>>;

/** No height: the pane must match `:host(.dialog-shell--large)`. `never` also stops it as an inferred extra key. */
export type LargeDialogShellConfigOverrides = Omit<DialogConfig<unknown, never>, 'height' | 'maxHeight'> & {
    height?: never;
    maxHeight?: never;
};

type DialogShellSize = Pick<DialogShellOpenConfig, 'width' | 'maxWidth' | 'maxHeight'>;

// Unique per dialog, so stacked dialogs are each labelled by their own title.
let nextTitleId = 0;

/**
 * Caller settings win; override the size only with a reason.
 * `T` stays the caller's own type: a full `DialogConfig` default would type `providers` for an unknown `DialogRef`.
 */
export function dialogShellConfig<T extends DialogConfig<unknown, never> = Record<never, never>>(
    config: T = {} as T
): DialogShellOpenConfig & Omit<T, keyof DialogShellOpenConfig> {
    return {
        ...config,
        ...shellDefaults(config, {
            width: DIALOG_SHELL_WIDTH,
            maxWidth: DIALOG_SHELL_MAX_WIDTH,
            maxHeight: DIALOG_SHELL_MAX_HEIGHT,
        }),
    };
}

/** Caller settings win, except the fixed height. `maxWidth` is set because the CDK default (80vw) would clamp it. */
export function largeDialogShellConfig<T extends LargeDialogShellConfigOverrides = Record<never, never>>(
    config: T = {} as T
): LargeDialogShellOpenConfig & Omit<T, keyof LargeDialogShellOpenConfig> {
    return {
        ...config,
        ...shellDefaults(config, {
            width: LARGE_DIALOG_SHELL_WIDTH,
            maxWidth: LARGE_DIALOG_SHELL_WIDTH,
            maxHeight: LARGE_DIALOG_SHELL_HEIGHT,
        }),
        // Again after the defaults: a caller's maxHeight that got past the types must not win.
        maxHeight: LARGE_DIALOG_SHELL_HEIGHT,
        height: LARGE_DIALOG_SHELL_HEIGHT,
    };
}

// `??`: a key passed as `undefined` keeps the default.
function shellDefaults(config: DialogConfig<unknown, never>, size: DialogShellSize): DialogShellOpenConfig {
    return {
        width: config.width ?? size.width,
        maxWidth: config.maxWidth ?? size.maxWidth,
        maxHeight: config.maxHeight ?? size.maxHeight,
        ariaModal: config.ariaModal ?? true,
        ariaLabelledBy: config.ariaLabelledBy ?? `dialog-shell-title-${nextTitleId++}`,
    };
}
