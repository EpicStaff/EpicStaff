import { Component, computed, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { CHAT_BINDING_DEFAULTS, ChatBinding } from '../../models/chat.model';
import { ChatBindingActionsService } from '../../services/chat-binding-actions.service';
import { ChatDesksStorageService } from '../../services/chat-desks-storage.service';
import { DeskRailComponent } from './desk-rail.component';

const desk = (overrides: Partial<ChatBinding>): ChatBinding => ({
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Support',
    bot_display_name: 'Support',
    public_key: 'pk',
    is_active: true,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
    delivery_url: '',
    messages_endpoint: 'http://localhost/chat/server/v1/bindings/b-1/messages',
    bot_api_enabled: false,
    bot_source_mode: 'any',
    bot_allowed_source_cidrs: [],
    delivery_failing_since: null,
    delivery_last_error: '',
    telegram: null,
    ...overrides,
});

const DESKS: ChatBinding[] = [
    desk({ id: 'b-2', name: 'Sales', is_active: false }),
    desk({ id: 'b-1', name: 'Support' }),
    desk({ id: 'b-3', name: 'Billing', broken_reason: 'flow deleted' }),
];

@Component({ template: '' })
class StubPageComponent {}

// The failed state's Retry button collapses its label on overflow, which jsdom cannot measure.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** The storage's state as the rail reads it: a loaded list by default. */
function createDesksStorage() {
    const desks = signal<ChatBinding[]>(DESKS);
    const landedRequest = signal(1);
    const loadFailed = signal(false);
    return {
        desks,
        landedRequest,
        loadFailed,
        isLoaded: computed(() => landedRequest() > 0),
        reload: vi.fn(() => 2),
    };
}

describe('DeskRailComponent', () => {
    let fixture: ComponentFixture<DeskRailComponent>;
    let canCreate: boolean;
    let desksStorage: ReturnType<typeof createDesksStorage>;
    const bindingActions = { create: vi.fn<() => Observable<ChatBinding | null>>() };

    function render(): void {
        fixture = TestBed.createComponent(DeskRailComponent);
        fixture.detectChanges();
    }

    const newDesk = (): HTMLButtonElement | null =>
        (fixture.nativeElement as HTMLElement).querySelector('.desk-rail__new');

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        canCreate = true;
        desksStorage = createDesksStorage();
        TestBed.configureTestingModule({
            imports: [DeskRailComponent],
            providers: [
                provideRouter([{ path: 'chat-bindings/:bindingId', component: StubPageComponent }]),
                { provide: ChatDesksStorageService, useValue: desksStorage },
                { provide: ChatBindingActionsService, useValue: bindingActions },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Chats && (action !== ActionCode.Create || canCreate),
                    },
                },
            ],
        });
    });

    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    it('offers Create desk only with the chats create permission', () => {
        render();
        expect(newDesk()).not.toBeNull();

        canCreate = false;
        render();
        expect(newDesk()).toBeNull();
    });
});
