import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Route, Router, RouterOutlet } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { routes } from './app.routes';
import { PermissionsService } from './services/auth/permissions.service';
import { ConfigService } from './services/config';

const findRoute = (list: Route[], path: string): Route | undefined => {
    for (const route of list) {
        if (route.path === path) return route;
        const nested = findRoute(route.children ?? [], path);
        if (nested) return nested;
    }
    return undefined;
};

@Component({ template: '' })
class StubPageComponent {}

@Component({ imports: [RouterOutlet], template: '<router-outlet />' })
class StubShellComponent {}

describe('chat routes', () => {
    it('lands both /chat-bindings and the old /chat on All desks, and opens a desk by id', async () => {
        const chat = findRoute(routes, 'chat-bindings')!;
        // The real redirects, with the guards left out and the lazy shell and pages stubbed.
        const pagesStubbed = (chat.children ?? []).map((child) =>
            child.loadComponent ? { path: child.path, component: StubPageComponent } : child
        );
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    findRoute(routes, 'chat')!,
                    { path: chat.path, component: StubShellComponent, children: pagesStubbed },
                ]),
            ],
        });
        const router = TestBed.inject(Router);

        await router.navigateByUrl('/chat-bindings');
        expect(router.url).toBe('/chat-bindings/all');

        await router.navigateByUrl('/chat-bindings/b-1');
        expect(router.url).toBe('/chat-bindings/b-1');

        await router.navigateByUrl('/chat');
        expect(router.url).toBe('/chat-bindings/all');
    });
});

describe('plugin store routes', () => {
    /**
     * The real route, its guards, redirects and data kept, every lazy page stubbed: a shell with an outlet where it has
     * children, a blank page where it has none.
     */
    const stubbed = (route: Route): Route => {
        const children = route.children?.map(stubbed);
        if (!route.loadComponent) return { ...route, children };
        return {
            ...route,
            loadComponent: undefined,
            children,
            component: children ? StubShellComponent : StubPageComponent,
        };
    };

    /** Signed in as a Member (no SuperAdmin rights); the plugin platform on. Lands refused navigations on /agents. */
    function navigateAsMember(): Router {
        const permissions: Partial<PermissionsService> = {
            isSuperadmin: false,
            canAccessWorkspace: () => false,
            resolveDefaultWorkspaceTab: () => null,
            resolveDefaultRoute: () => '/agents',
            canInAnyOrg: () => false,
        };
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    stubbed(findRoute(routes, 'workspace')!),
                    stubbed(findRoute(routes, 'plugin-store')!),
                    { path: 'agents', component: StubPageComponent },
                ]),
                { provide: PermissionsService, useValue: permissions },
                { provide: ConfigService, useValue: { isPluginsEnabled: true } },
            ],
        });
        return TestBed.inject(Router);
    }

    it.each([
        ['the Store', '/plugin-store', '/plugin-store'],
        ["a plugin's page", '/plugin-store/4/weather', '/plugin-store/4/weather'],
        [
            'the old Store address, through the workspace and its SuperAdmin guards',
            '/workspace/plugin-market/store',
            '/plugin-store',
        ],
        ['the market sources, which stay with SuperAdmins', '/workspace/plugin-market/sources', '/agents'],
    ])('a Member who opens %s lands on the right page', async (_case, url, landing) => {
        const router = navigateAsMember();

        await router.navigateByUrl(url);

        expect(router.url).toBe(landing);
    });

    it('sends everyone away from the Store while the plugin platform is off', async () => {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    stubbed(findRoute(routes, 'plugin-store')!),
                    { path: 'agents', component: StubPageComponent },
                ]),
                { provide: PermissionsService, useValue: { resolveDefaultRoute: () => '/agents' } },
                { provide: ConfigService, useValue: { isPluginsEnabled: false } },
            ],
        });
        const router = TestBed.inject(Router);

        await router.navigateByUrl('/plugin-store');

        expect(router.url).toBe('/agents');
    });
});

describe('agents route', () => {
    it.each([
        { role: 'agents', readable: ResourceCode.Agents, landing: '/agents' },
        { role: 'tools only', readable: ResourceCode.Tools, landing: '/agents' },
        { role: 'neither', readable: ResourceCode.Flows, landing: '/flows' },
    ])('lets a user who may read $role land on $landing', async ({ readable, landing }) => {
        const { path, canActivate, data } = findRoute(routes, 'agents')!;
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    { path, canActivate, data, component: StubPageComponent },
                    { path: 'flows', component: StubPageComponent },
                ]),
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === readable && action === ActionCode.Read,
                        resolveDefaultRoute: () => '/flows',
                    },
                },
            ],
        });
        const router = TestBed.inject(Router);

        await router.navigateByUrl('/agents');

        expect(router.url).toBe(landing);
    });
});
