import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { GetMeResponse } from '@shared/models';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { AvailablePlugin } from '../models/available-plugin.model';
import { pluginPageMatcher } from '../pages/plugin-host-page/plugin-page.matcher';
import { buildAvailablePlugin, buildAvailablePluginNavigationItem } from '../testing/plugin-fixtures';
import { AppNavigationService } from './app-navigation.service';
import { AvailablePluginsStorageService } from './available-plugins-storage.service';

const ASG = buildAvailablePlugin({
    identifier: 'asg',
    name: 'ASG',
    navigation: [
        buildAvailablePluginNavigationItem({ label: 'Overview', path: '/' }),
        buildAvailablePluginNavigationItem({ label: 'Projects', path: '/projects' }),
        buildAvailablePluginNavigationItem({ label: 'Broken', path: '/projects/' }),
        buildAvailablePluginNavigationItem({ label: ' ', path: '/blank' }),
    ],
});
const WEATHER = buildAvailablePlugin();

describe('AppNavigationService', () => {
    // Signals, like the real services' state, so `canManageApps` follows a change.
    const isSuperadmin = signal(false);
    const isPluginsEnabled = signal(true);
    const plugins = signal<AvailablePlugin[]>([]);
    let service: AppNavigationService;
    let router: Router;

    beforeEach(() => {
        isSuperadmin.set(false);
        isPluginsEnabled.set(true);
        plugins.set([ASG, WEATHER]);
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    { matcher: pluginPageMatcher, children: [] },
                    { path: '**', children: [] },
                ]),
                {
                    provide: AvailablePluginsStorageService,
                    useValue: { plugins, loadedOrgId: signal(1) },
                },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 7 } as GetMeResponse) } },
                {
                    provide: PermissionsService,
                    useValue: {
                        resolveDefaultRoute: () => '/agents',
                        get isSuperadmin(): boolean {
                            return isSuperadmin();
                        },
                    },
                },
                {
                    provide: ConfigService,
                    useValue: {
                        get isPluginsEnabled(): boolean {
                            return isPluginsEnabled();
                        },
                    },
                },
            ],
        });
        service = TestBed.inject(AppNavigationService);
        router = TestBed.inject(Router);
    });

    afterEach(() => {
        localStorage.clear();
        sessionStorage.clear();
    });

    it('follows the address into an app and builds its menu, dropping an item with a broken path or a blank label', async () => {
        await router.navigateByUrl('/flows/my');
        expect(service.context()).toEqual({ kind: 'epicstaff' });
        expect(service.currentApp()).toBeNull();

        await router.navigateByUrl('/plugins/asg/projects/2?tab=content');
        expect(service.context()).toEqual({ kind: 'app', identifier: 'asg', pageSegments: ['projects', '2'] });
        expect(service.currentApp()).toBe(ASG);
        expect(service.menu().map(({ label, link }) => [label, link])).toEqual([
            ['Overview', ['/plugins', 'asg']],
            ['Projects', ['/plugins', 'asg', 'projects']],
        ]);
    });

    it.each([
        { name: 'a zero-width space', label: '\u200B' },
        { name: 'bidi marks and a word joiner', label: '\u200E\u202E\u2060' },
        { name: 'spaces around a zero-width joiner', label: ' \u00A0\u200D ' },
        { name: 'a Hangul filler', label: '\u3164' },
        { name: 'a braille pattern blank', label: '\u2800' },
        { name: 'an emoji variation selector', label: '\uFE0F' },
        { name: 'a combining grapheme joiner', label: '\u034F' },
    ])('drops an item whose label is only $name, which draws nothing', async ({ label }) => {
        plugins.set([
            buildAvailablePlugin({
                identifier: 'asg',
                name: 'ASG',
                navigation: [
                    buildAvailablePluginNavigationItem({ label, path: '/filler' }),
                    buildAvailablePluginNavigationItem({ label: '\u200BProjects', path: '/projects' }),
                ],
            }),
        ]);

        await router.navigateByUrl('/plugins/asg');

        expect(service.menu().map(({ path }) => path)).toEqual(['/projects']);
    });

    it('keeps a label with a space inside, one in another script, and one with an emoji', async () => {
        plugins.set([
            buildAvailablePlugin({
                identifier: 'asg',
                name: 'ASG',
                navigation: [
                    buildAvailablePluginNavigationItem({ label: 'All projects', path: '/projects' }),
                    buildAvailablePluginNavigationItem({ label: '프로젝트', path: '/korean' }),
                    // A star with the variation selector that asks for its emoji style.
                    buildAvailablePluginNavigationItem({ label: '\u2B50\uFE0F Starred', path: '/starred' }),
                ],
            }),
        ]);

        await router.navigateByUrl('/plugins/asg');

        expect(service.menu().map(({ label }) => label)).toEqual(['All projects', '프로젝트', '\u2B50\uFE0F Starred']);
    });

    it('lets only a SuperAdmin manage apps, and only while plugins are on', () => {
        expect(service.canManageApps()).toBe(false);

        isSuperadmin.set(true);
        expect(service.canManageApps()).toBe(true);

        isPluginsEnabled.set(false);
        expect(service.canManageApps()).toBe(false);
    });
});
