import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Route, Router, RouterOutlet } from '@angular/router';

import { routes } from './app.routes';
import { permissionGuard } from './core/guards/workspace.guard';
import { chatEnabledGuard } from './features/chat/guards/chat-enabled.guard';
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
    it('serves All desks and a desk page inside the desks shell, behind the chat guards; the bare path opens All desks', () => {
        const chat = findRoute(routes, 'chat-bindings')!;
        expect(chat.canActivate).toEqual([chatEnabledGuard, permissionGuard]);
        // The shell holds the desk rail, so it stays while the pages below it change.
        expect(typeof chat.loadComponent).toBe('function');
        const [bare, ...pages] = chat.children ?? [];
        expect(bare).toEqual({ path: '', redirectTo: 'all', pathMatch: 'full' });
        expect(pages.map((child) => child.path)).toEqual(['all', ':bindingId']);
        expect(pages.every((child) => typeof child.loadComponent === 'function')).toBe(true);
    });

    it('redirects the old chat page to the desks', () => {
        expect(findRoute(routes, 'chat')).toEqual(
            expect.objectContaining({ redirectTo: 'chat-bindings', pathMatch: 'full' })
        );
    });

    it('lands both /chat-bindings and the old /chat on All desks', async () => {
        const chat = findRoute(routes, 'chat-bindings')!;
        // The real redirects, with the guards let through and the lazy shell and pages stubbed.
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

    /** Signed in with the permissions given; the plugin platform on. Lands refused navigations on /agents. */
    function navigateAs(isSuperadmin: boolean): Router {
        const permissions: Partial<PermissionsService> = {
            get isSuperadmin(): boolean {
                return isSuperadmin;
            },
            canAccessWorkspace: () => isSuperadmin,
            resolveDefaultWorkspaceTab: () => (isSuperadmin ? '/workspace/main' : null),
            resolveDefaultRoute: () => (isSuperadmin ? '/workspace/main' : '/agents'),
            canInAnyOrg: () => isSuperadmin,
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
        const router = navigateAs(false);

        await router.navigateByUrl(url);

        expect(router.url).toBe(landing);
    });

    it.each([
        ['/workspace/plugin-market', '/workspace/plugin-market/sources'],
        ['/workspace/plugin-market/store', '/plugin-store'],
    ])('a SuperAdmin who opens %s lands on %s', async (url, landing) => {
        const router = navigateAs(true);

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
