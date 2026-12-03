import { roleDisplayName } from './role-display-name.util';

describe('roleDisplayName', () => {
    it.each([
        ['Member', 'Editor'],
        ['Org Admin', 'Org Admin'],
        ['Viewer', 'Viewer'],
        ['Superadmin', 'Superadmin'],
        ['Flow Designer', 'Flow Designer'],
        ['Members', 'Members'],
        ['Editor', 'Editor (custom)'],
        ['editor', 'editor (custom)'],
        ['', ''],
    ])('shows the role named %j as %j', (roleName, expected) => {
        expect(roleDisplayName(roleName)).toBe(expected);
    });
});
