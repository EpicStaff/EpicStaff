import { TestBed } from '@angular/core/testing';
import { AppStorageService } from '@shared/services';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { providePluginsStorages } from '../plugins.providers';
import { AppReturnUrlService } from './app-return-url.service';
import { AvailablePluginsStorageService } from './available-plugins-storage.service';
import { PluginsAdminStorageService } from './plugins-admin-storage.service';

describe('AppReturnUrlService', () => {
    afterEach(() => sessionStorage.clear());

    function create(): AppReturnUrlService {
        TestBed.configureTestingModule({
            providers: [
                // The feature's real registration; its other storages are stubbed, they are not under test.
                ...providePluginsStorages(),
                { provide: AvailablePluginsStorageService, useValue: { clear: () => undefined } },
                { provide: PluginsAdminStorageService, useValue: { clear: () => undefined } },
                { provide: PermissionsService, useValue: { resolveDefaultRoute: () => '/agents' } },
            ],
        });
        return TestBed.inject(AppReturnUrlService);
    }

    it('leads back only to an EpicStaff page of this organization, never to an app or a foreign address', () => {
        sessionStorage.setItem('epicstaff.appReturnUrl', '//evil.example.com');
        const service = create();
        expect(service.url()).toBe('/agents');

        service.record('/storage/files?folder=7');
        for (const url of ['/plugins/asg/projects?tab=1', '//evil.example.com/flows', 'https://evil.example.com']) {
            service.record(url);
        }
        expect(service.url()).toBe('/storage/files?folder=7');

        // An organization switch or a logout clears every storage.
        TestBed.inject(AppStorageService).clearAll();
        expect(service.url()).toBe('/agents');
    });

    it('survives a reload in the same tab, and stays forgotten after a reload once the storages were cleared', () => {
        create().record('/tools/mcp');
        TestBed.resetTestingModule();
        const reloaded = create();
        expect(reloaded.url()).toBe('/tools/mcp');

        TestBed.inject(AppStorageService).clearAll();
        TestBed.resetTestingModule();

        expect(create().url()).toBe('/agents');
    });
});
