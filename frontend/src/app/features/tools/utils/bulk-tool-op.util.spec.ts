import { buildSingleDeleteWithUsageDialog } from './bulk-tool-op.util';

describe('tool delete dialogs', () => {
    it('escapes the tool name in the confirmation HTML', () => {
        expect(buildSingleDeleteWithUsageDialog('<i>t</i>', 1, 0, 0, 7).message).toContain('&lt;i&gt;t&lt;/i&gt;');
    });
});
