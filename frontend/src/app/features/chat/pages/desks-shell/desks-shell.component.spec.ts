import { BreakpointObserver, BreakpointState } from '@angular/cdk/layout';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Route } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { map, Observable, of } from 'rxjs';

import { routes } from '../../../../app.routes';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { CHAT_BINDING_DEFAULTS, ChatBinding } from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatBindingActionsService } from '../../services/chat-binding-actions.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';

const desk = (id: string, name: string): ChatBinding => ({
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id,
    org_id: 1,
    graph_id: 5,
    name,
    bot_display_name: name,
    public_key: 'pk',
    is_active: true,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
    delivery_url: '',
    messages_endpoint: `http://localhost/chat/server/v1/bindings/${id}/messages`,
    bot_api_enabled: false,
    bot_source_mode: 'any',
    bot_allowed_source_cidrs: [],
    delivery_failing_since: null,
    delivery_last_error: '',
    telegram: null,
});

const DESKS = [desk('b-1', 'Support'), desk('b-2', 'Sales')];

@Component({ template: '<p class="stub-page">page</p>' })
class StubPageComponent {}

// The page header hides its subtitle when it does not fit, which jsdom cannot measure.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const findRoute = (list: Route[], path: string): Route | undefined => {
    for (const route of list) {
        if (route.path === path) return route;
        const nested = findRoute(route.children ?? [], path);
        if (nested) return nested;
    }
    return undefined;
};

/** The app's own desks route, guards let through and the pages stubbed. */
function desksRoute(): Route {
    const chat = findRoute(routes, 'chat-bindings')!;
    const children = (chat.children ?? []).map((child) =>
        child.loadComponent ? { path: child.path, component: StubPageComponent } : child
    );
    return { ...chat, canActivate: [], children };
}

describe('DesksShellComponent', () => {
    const readyEpoch = signal(0);
    const waitingByBinding = signal<Record<string, number>>({});
    const chatApi = { getBindings: vi.fn(() => of(DESKS)), getMyAliases: vi.fn(() => of([])) };
    let harness: RouterTestingHarness;

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        localStorage.clear();
        readyEpoch.set(0);
        TestBed.configureTestingModule({
            providers: [
                provideRouter([desksRoute()]),
                { provide: ChatApiService, useValue: chatApi },
                { provide: ChatInboxStreamService, useValue: { readyEpoch, waitingByBinding } },
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: ChatBindingActionsService, useValue: { create: vi.fn(() => of(null)) } },
                { provide: ToastService, useValue: { error: vi.fn() } },
                {
                    provide: BreakpointObserver,
                    useValue: {
                        observe: (): Observable<BreakpointState> =>
                            of(false).pipe(map((matches) => ({ matches, breakpoints: {} }))),
                    },
                },
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        harness = await RouterTestingHarness.create();
        await harness.navigateByUrl('/chat-bindings/all');
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    it('loads the desks and my names on them once on open, again on a stream ready and for a newly active org, not for a logout', () => {
        expect(chatApi.getBindings).toHaveBeenCalledTimes(1);
        expect(chatApi.getMyAliases).toHaveBeenCalledTimes(1);

        readyEpoch.update((value) => value + 1);
        harness.detectChanges();
        expect(chatApi.getBindings).toHaveBeenCalledTimes(2);
        expect(chatApi.getMyAliases).toHaveBeenCalledTimes(2);

        const activeOrg = TestBed.inject(ActiveOrgService);
        activeOrg.set(2);
        harness.detectChanges();
        expect(chatApi.getBindings).toHaveBeenCalledTimes(3);
        expect(chatApi.getMyAliases).toHaveBeenCalledTimes(3);

        activeOrg.set(null);
        harness.detectChanges();
        expect(chatApi.getBindings).toHaveBeenCalledTimes(3);
        expect(chatApi.getMyAliases).toHaveBeenCalledTimes(3);
    });
});
