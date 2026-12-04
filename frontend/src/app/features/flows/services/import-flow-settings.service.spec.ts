import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ImportFlowSettingsService } from './import-flow-settings.service';

describe('ImportFlowSettingsService', () => {
    const canUpdateFlows = signal(false);
    let service: ImportFlowSettingsService;

    beforeEach(() => {
        localStorage.clear();
        canUpdateFlows.set(false);
        const permissions = {
            can: (resource: ResourceCode, action: ActionCode) =>
                resource === ResourceCode.Flows && action === ActionCode.Update && canUpdateFlows(),
        };

        TestBed.configureTestingModule({
            providers: [{ provide: PermissionsService, useValue: permissions as unknown as PermissionsService }],
        });
        service = TestBed.inject(ImportFlowSettingsService);
        service.update({ preserveUuids: true, replaceExisting: true });
    });

    it.each<[string, boolean, boolean, boolean]>([
        ['the user cannot update flows', false, true, false],
        ['preserveUuids is off', true, false, false],
        ['the user can update flows and preserveUuids is on', true, true, true],
    ])('sends replaceExisting only when allowed: %s', (_case, canUpdate, preserveUuids, expected) => {
        canUpdateFlows.set(canUpdate);
        service.update({ preserveUuids });

        expect(service.requestSettings()).toEqual({ preserveUuids, replaceExisting: expected, importLabels: true });
        // the stored choice survives, so it comes back once the request may carry it
        expect(service.settings().replaceExisting).toBe(true);
    });
});
