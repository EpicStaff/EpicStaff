import { DialogConfig } from '@angular/cdk/dialog';

import {
    DIALOG_SHELL_MAX_HEIGHT,
    DIALOG_SHELL_MAX_WIDTH,
    DIALOG_SHELL_WIDTH,
    dialogShellConfig,
    LARGE_DIALOG_SHELL_HEIGHT,
    LARGE_DIALOG_SHELL_WIDTH,
    largeDialogShellConfig,
} from './dialog-shell.config';

describe('dialogShellConfig', () => {
    it('keeps the shared settings for a key the caller passes as undefined', () => {
        // Typed as a caller forwarding its own optional settings, where any of them may be unset.
        const callerConfig: DialogConfig<unknown, never> = {
            width: undefined,
            maxWidth: undefined,
            maxHeight: undefined,
            ariaModal: undefined,
            ariaLabelledBy: undefined,
        };

        const config = dialogShellConfig(callerConfig);

        expect(config.width).toBe(DIALOG_SHELL_WIDTH);
        expect(config.maxWidth).toBe(DIALOG_SHELL_MAX_WIDTH);
        expect(config.maxHeight).toBe(DIALOG_SHELL_MAX_HEIGHT);
        expect(config.ariaModal).toBe(true);
        expect(config.ariaLabelledBy).toMatch(/\S/);
    });

    it('lets the caller width, max width and title id win over the shared ones', () => {
        const config = dialogShellConfig({ width: '800px', maxWidth: '90vw', ariaLabelledBy: 'my-title' });

        expect(config.width).toBe('800px');
        expect(config.maxWidth).toBe('90vw');
        expect(config.ariaLabelledBy).toBe('my-title');
    });
});

describe('largeDialogShellConfig', () => {
    // Stacked dialogs are each labelled by their own title.
    it('gives every dialog its own title id', () => {
        const first = largeDialogShellConfig().ariaLabelledBy;
        const second = largeDialogShellConfig().ariaLabelledBy;

        expect(first).toMatch(/\S/);
        expect(second).toMatch(/\S/);
        expect(second).not.toBe(first);
    });

    it('lets the caller settings win and keeps the rest of them', () => {
        const config = largeDialogShellConfig({
            width: '900px',
            maxWidth: '95vw',
            ariaLabelledBy: 'my-title',
            data: { secretId: 3 },
        });

        expect(config).toMatchObject({
            width: '900px',
            maxWidth: '95vw',
            ariaLabelledBy: 'my-title',
            data: { secretId: 3 },
        });
    });

    // The pane and the large shell's own height in its stylesheet must agree, or the dialog's content overflows.
    it('keeps the large height whatever height a caller passes', () => {
        const config: { height?: unknown; maxHeight?: unknown } = largeDialogShellConfig(
            // @ts-expect-error a large dialog takes no height of its own
            { height: '600px', maxHeight: '90vh' }
        );

        expect(config.height).toBe(LARGE_DIALOG_SHELL_HEIGHT);
        expect(config.maxHeight).toBe(LARGE_DIALOG_SHELL_HEIGHT);
    });

    it('keeps the large settings for a key the caller passes as undefined', () => {
        // Typed as a caller forwarding its own optional settings, where any of them may be unset.
        const callerConfig: Pick<
            DialogConfig<unknown, never>,
            'width' | 'maxWidth' | 'ariaModal' | 'ariaLabelledBy'
        > = {
            width: undefined,
            maxWidth: undefined,
            ariaModal: undefined,
            ariaLabelledBy: undefined,
        };

        const config = largeDialogShellConfig(callerConfig);

        expect(config.width).toBe(LARGE_DIALOG_SHELL_WIDTH);
        // The CDK's own 80vw max width would otherwise clamp the width.
        expect(config.maxWidth).toBe(LARGE_DIALOG_SHELL_WIDTH);
        expect(config.height).toBe(LARGE_DIALOG_SHELL_HEIGHT);
        expect(config.maxHeight).toBe(LARGE_DIALOG_SHELL_HEIGHT);
        expect(config.ariaModal).toBe(true);
        expect(config.ariaLabelledBy).toMatch(/\S/);
    });
});
