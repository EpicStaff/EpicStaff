import { USER_ACTION_FIELD_CATALOG } from '../models/audit-user-action-filter-options';

describe('user action timed_out', () => {
    it('can be picked in the Action filter', () => {
        const actionField = USER_ACTION_FIELD_CATALOG.builderFields.find((field) => field.field === 'action');
        const options = actionField && 'options' in actionField ? actionField.options : [];

        // A request the deadline closed is recorded by the system as `timed_out`.
        expect(options.map((option) => option.value)).toContain('timed_out');
    });
});
