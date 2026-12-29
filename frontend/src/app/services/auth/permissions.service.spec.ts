import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';

import { ConfigService } from '../config';
import { PermissionsService } from './permissions.service';

function serviceWith(
    grants: Partial<Record<ResourceCode, ActionCode[]>>,
    {
        isPluginsEnabled = false,
        isRealtimeEnabled = false,
    }: { isPluginsEnabled?: boolean; isRealtimeEnabled?: boolean } = {}
): PermissionsService {
    TestBed.configureTestingModule({
        providers: [provideHttpClient(), { provide: ConfigService, useValue: { isPluginsEnabled, isRealtimeEnabled } }],
    });
    const service = TestBed.inject(PermissionsService);
    service.setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: { id: 1, name: 'Custom' },
        permissions: grants as ActivePermissions['permissions'],
    });
    return service;
}

describe('PermissionsService', () => {
    it.each<[string, Partial<Record<ResourceCode, ActionCode[]>>, string | null, string]>([
        [
            'files over knowledge and key-value tables',
            {
                [ResourceCode.KeyValueTables]: [ActionCode.Read],
                [ResourceCode.KnowledgeSources]: [ActionCode.Read],
                [ResourceCode.Files]: [ActionCode.Read],
            },
            '/storage/files',
            '/storage/files',
        ],
        [
            'knowledge over key-value tables',
            {
                [ResourceCode.KeyValueTables]: [ActionCode.Read],
                [ResourceCode.KnowledgeSources]: [ActionCode.Read],
            },
            '/storage/knowledge-sources',
            '/storage/knowledge-sources',
        ],
        [
            'key-value tables alone',
            { [ResourceCode.KeyValueTables]: [ActionCode.Read] },
            '/storage/key-value-tables',
            '/storage/key-value-tables',
        ],
        ['tools alone, which are on the Agents page', { [ResourceCode.Tools]: [ActionCode.Read] }, null, '/agents'],
        ['no storage read, falling back to the profile', {}, null, '/profile'],
    ])('opens the storage tab and start page for %s', (_case, grants, storageTab, defaultRoute) => {
        const service = serviceWith(grants);

        expect(service.resolveStorageTab()).toBe(storageTab);
        expect(service.resolveDefaultRoute()).toBe(defaultRoute);
    });

    const VOICE_READ = { [ResourceCode.Voice]: [ActionCode.Read] };

    it.each<[string, Partial<Record<ResourceCode, ActionCode[]>>, boolean, boolean, boolean]>([
        ['audit read with plugins on', { [ResourceCode.Audit]: [ActionCode.Read] }, true, true, true],
        ['audit read with plugins off', { [ResourceCode.Audit]: [ActionCode.Read] }, false, false, false],
        ['a settings permission without audit read', { [ResourceCode.Webhooks]: [ActionCode.Read] }, true, false, true],
    ])('settings access for %s', (_case, grants, isPluginsEnabled, pluginActivity, settings) => {
        const service = serviceWith(grants, { isPluginsEnabled });

        expect(service.canSeePluginActivity()).toBe(pluginActivity);
        expect(service.canOpenConfigureModelsDialog()).toBe(settings);
    });

    it.each<[string, Partial<Record<ResourceCode, ActionCode[]>>, boolean, boolean]>([
        ['Voice read with voice on', VOICE_READ, true, true],
        ['Voice read with voice off', VOICE_READ, false, false],
        ['no Voice read with voice on', { [ResourceCode.LlmConfigs]: [ActionCode.Read] }, true, false],
    ])('Voice / Twilio settings for %s', (_case, grants, isRealtimeEnabled, visible) => {
        expect(serviceWith(grants, { isRealtimeEnabled }).canSeeVoiceSettings()).toBe(visible);
    });

    it.each<[string, ActionCode[], boolean]>([
        ['Read and Update', [ActionCode.Read, ActionCode.Update], true],
        ['Read only', [ActionCode.Read], false],
        ['Update only', [ActionCode.Update], false],
        ['Read, Create and Use without Update', [ActionCode.Read, ActionCode.Create, ActionCode.Use], false],
        ['nothing', [], false],
    ])('lets a role with %s on secrets enter secret values', (_case, secretActions, canEnter) => {
        expect(serviceWith({ [ResourceCode.Secrets]: secretActions }).canEnterSecretValues()).toBe(canEnter);
    });

    it.each([
        { isRealtimeEnabled: true, settings: true },
        { isRealtimeEnabled: false, settings: false },
    ])(
        'opens settings for a role with only Voice read: $settings, when voice on is $isRealtimeEnabled',
        ({ isRealtimeEnabled, settings }) => {
            expect(serviceWith(VOICE_READ, { isRealtimeEnabled }).canOpenConfigureModelsDialog()).toBe(settings);
        }
    );
});
