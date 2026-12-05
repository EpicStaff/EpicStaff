import { buildOrganizationDeleteContent, buildUserDeleteContent } from './delete-impact-message.util';

describe('delete impact messages', () => {
    it('escapes markup in the names shown in the delete confirmation', () => {
        expect(
            buildOrganizationDeleteContent('<img src=x>', { organization_id: 3, affected_resources: {} }).message
        ).toBe(
            'You are about to permanently delete <strong>&lt;img src=x&gt;</strong> organization. This action is irreversible.'
        );
        expect(
            buildUserDeleteContent(
                { name: 'Alice<!--', email: 'a&b@example.com' },
                { user_id: 7, affected_resources: {} }
            ).message
        ).toBe(
            'The user account for <strong>Alice&lt;!-- (a&amp;b@example.com)</strong> will be permanently deleted from the EpicStaff system.'
        );
    });
});
