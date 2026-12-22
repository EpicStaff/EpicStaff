import { DialogConfig } from '@angular/cdk/dialog';

import { dialogShellConfig } from './dialog-shell.config';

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

        expect(config.width).toBe('560px');
        expect(config.maxWidth).toBe('calc(100vw - 32px)');
        expect(config.maxHeight).toBe('calc(100vh - 80px)');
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
