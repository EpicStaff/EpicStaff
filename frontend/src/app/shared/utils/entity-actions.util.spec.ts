import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ConfigService } from '../../services/config';
import { canOnEntity, selectionDenialReason } from './entity-actions.util';

function permissionsWith(permissions: ActivePermissions['permissions']): PermissionsService {
    TestBed.configureTestingModule({
        providers: [provideHttpClient(), { provide: ConfigService, useValue: { apiUrl: '/api/' } }],
    });
    const service = TestBed.inject(PermissionsService);
    service.setActivePermissions({ org_id: 1, is_superadmin: false, role: null, permissions });
    return service;
}

const FLOWS_READ_UPDATE = { [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] } as Record<
    ResourceCode,
    ActionCode[]
>;

describe('canOnEntity', () => {
    it.each([
        ['an action the item lists', [ActionCode.Read, ActionCode.Update], ActionCode.Update, true],
        ['an action the item does not list, though the type grants it', [ActionCode.Read], ActionCode.Update, false],
        ['any action on an item that lists none', [], ActionCode.Read, false],
    ])('answers from the item for %s', (_case, allowed, action, expected) => {
        const permissions = permissionsWith(FLOWS_READ_UPDATE);

        expect(canOnEntity({ entity_actions_allowed: allowed }, action, permissions, ResourceCode.Flows)).toBe(
            expected
        );
    });

    it.each([
        [ActionCode.Update, true],
        [ActionCode.Delete, false],
    ])('falls back to the type-level %s on an item without its own actions', (action, expected) => {
        const permissions = permissionsWith(FLOWS_READ_UPDATE);

        expect(canOnEntity({}, action, permissions, ResourceCode.Flows)).toBe(expected);
    });

    it('lets a superadmin act on an item loaded with every action and on one without its own actions', () => {
        const permissions = permissionsWith('*');
        const everyFlowAction = [ActionCode.Read, ActionCode.Update, ActionCode.Delete, ActionCode.Export];

        expect(
            canOnEntity({ entity_actions_allowed: everyFlowAction }, ActionCode.Delete, permissions, ResourceCode.Flows)
        ).toBe(true);
        expect(canOnEntity({}, ActionCode.Delete, permissions, ResourceCode.Flows)).toBe(true);
    });
});

describe('selectionDenialReason', () => {
    it.each([
        { case: 'every item allowed', allowed: [true, true], expected: null },
        { case: 'nothing selected', allowed: [], expected: null },
        { case: 'one refused', allowed: [true, false], expected: "You can't delete 1 of the selected items" },
        { case: 'two refused', allowed: [false, true, false], expected: "You can't delete 2 of the selected items" },
    ])('$case', ({ allowed, expected }) => {
        expect(selectionDenialReason(allowed, (isAllowed) => isAllowed, 'delete')).toBe(expected);
    });
});
