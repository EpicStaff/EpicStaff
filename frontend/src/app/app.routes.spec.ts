import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Route, Router, RouterOutlet } from '@angular/router';

import { routes } from './app.routes';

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
