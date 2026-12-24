// Pins the example canvas page at /flows/templates/:slug: a removed example and any other load failure show their own
// states, without "Save as flow"; "Save as flow and try in chat" is not offered while the copy remembered for the
// example cannot be read, and saves one copy however often it is clicked.
// Component layer: the page behind its route, the backend played by HttpTestingController.
import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { provideLoadedExecutionTimeoutLimits } from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { FlowGraphComponent } from '../../../../visual-programming/flow-graph/flow-graph.component';
import { ExampleFlowPageComponent } from './example-flow-page.component';

const DETAIL_URL = '/api/example-flows/triage/';
const SAVE_OPTIONS_URL = '/api/example-flows/triage/save-options/';
const BINDINGS_URL = '/chat/operator/v1/bindings';
// Matched without its query: a cache-busting parameter is the service's own business.
const isFlowRead = (request: HttpRequest<unknown>): boolean =>
    request.method === 'GET' && request.url === '/api/graphs/12/';
const TRY_LABELS = [
    'Save as flow and try in chat',
    'Save as new flow and try in chat',
    'Open test chat',
    'Try the changed flow',
];

/** An example a desk can answer with as it is: its Start declares the chat's inputs and its End maps a reply. */
const CHAT_READY_EXAMPLE = {
    slug: 'triage',
    name: 'Triage',
    description: 'An agent sorts incoming requests.',
    label_ids: [],
    order: 0,
    has_trigger_nodes: false,
    flow: {
        nodes: [
            {
                node_type: 'StartNode',
                id: 1,
                uuid: 'start-node',
                node_name: '__start__',
                variables: { chat_history: [], user_message: 'My invoice is wrong.' },
                metadata: {},
            },
            {
                node_type: 'EndNode',
                id: 2,
                uuid: 'end-node',
                node_name: '__end_node__',
                output_map: { reply: 'variables.reply' },
                metadata: {},
            },
        ],
    },
    agents: [],
    requirements: {
        llm_slots: [{ key: 'triage', kind: 'agent', label: 'Triage' }],
        knowledge_slots: [],
        has_trigger_nodes: false,
    },
};

@Component({ template: '' })
class StandInComponent {}

// jsdom has no ResizeObserver; the header buttons' overflow directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('ExampleFlowPageComponent', () => {
    let harness: RouterTestingHarness;
    let http: HttpTestingController;
    let config: { apiUrl: string; chatApiUrl: string; isChatEnabled: boolean };

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        config = { apiUrl: '/api/', chatApiUrl: '/chat/', isChatEnabled: false };
        TestBed.configureTestingModule({
            providers: [
                provideRouter(
                    [
                        { path: 'flows/templates/:slug', component: ExampleFlowPageComponent },
                        { path: 'flows/templates', component: StandInComponent },
                    ],
                    withComponentInputBinding()
                ),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: config },
                // As in the flow editor, the limits are loaded before a canvas reads them.
                provideLoadedExecutionTimeoutLimits(),
            ],
        });
        // jsdom cannot lay out the Foblex canvas; the states do not need it.
        TestBed.overrideComponent(FlowGraphComponent, { set: { template: '<div #flowHost></div>', imports: [] } });
        // A user who may save an example as a flow: a missing "Save as flow" comes from the failed load alone.
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: null,
            permissions: '*',
        });
        http = TestBed.inject(HttpTestingController);
        harness = await RouterTestingHarness.create();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    async function openExample(body: object, status = 200, statusText = 'OK'): Promise<void> {
        await harness.navigateByUrl('/flows/templates/triage');
        const request = await vi.waitFor(() => {
            harness.detectChanges();
            return http.expectOne({ method: 'GET', url: DETAIL_URL });
        });
        request.flush(body, { status, statusText });
    }

    function page(): HTMLElement {
        return harness.routeNativeElement!;
    }

    /** Each control's visible text, or its aria-label when it shows only an icon. */
    function controlNames(): string[] {
        return Array.from(page().querySelectorAll<HTMLElement>('button, a, [role="button"]')).map(
            (control) => control.textContent?.trim() || control.getAttribute('aria-label') || ''
        );
    }

    it('says a removed example is no longer available and links back to Templates', async () => {
        await openExample({ detail: 'Not found.' }, 404, 'Not Found');

        await vi.waitFor(() => {
            harness.detectChanges();
            expect(page().textContent).toContain('no longer available');
        });
        expect(page().querySelector('a[href="/flows/templates"]'), 'a link to Templates').not.toBeNull();
        expect(controlNames()).not.toContain('Save as flow');
    });

    it('shows the generic error state when loading fails otherwise', async () => {
        await openExample({ detail: 'Server error.' }, 500, 'Internal Server Error');

        await vi.waitFor(() => {
            harness.detectChanges();
            expect(page().textContent).toContain('could not be displayed');
        });
        expect(page().textContent).not.toContain('no longer available');
        expect(controlNames()).not.toContain('Save as flow');
    });

    describe('try in chat', () => {
        // The record of user 7 in organization 1.
        const RECORD_KEY = 'example-chat-try:7:1';

        function controlNamed(label: string): HTMLButtonElement | undefined {
            return Array.from(page().querySelectorAll('button')).find((button) => button.textContent?.trim() === label);
        }

        // Conversations are on and user 7 works in organization 1 with every permission (granted above).
        beforeEach(() => {
            localStorage.clear();
            config.isChatEnabled = true;
            TestBed.inject(ActiveOrgService).set(1);
            TestBed.inject(ProfileService).getCurrentUser().subscribe();
            http.expectOne({ method: 'GET', url: '/api/profile/' }).flush({ id: 7, is_superadmin: false });
        });

        afterEach(() => {
            localStorage.clear();
        });

        it('offers no try while the desks of the remembered copy cannot be read, and still offers Save as flow', async () => {
            localStorage.setItem(RECORD_KEY, JSON.stringify({ triage: { flowId: 12, saveVersion: 3, deskId: 'd1' } }));
            await openExample(CHAT_READY_EXAMPLE);

            const flowRead = await vi.waitFor(() => {
                harness.detectChanges();
                return http.expectOne(isFlowRead);
            });
            flowRead.flush({ id: 12, name: 'Triage', save_version: 3 });
            http.expectOne({ method: 'GET', url: BINDINGS_URL }).flush(
                { detail: 'Service unavailable.' },
                { status: 503, statusText: 'Service Unavailable' }
            );
            // The page reads the failure a tick later: wait until it has, then show what it decided.
            await harness.fixture.whenStable();
            harness.detectChanges();

            const controls = controlNames();
            expect(controls).toContain('Save as flow');
            for (const label of TRY_LABELS) expect(controls, label).not.toContain(label);
        });

        it('asks for the save options once when "Save as flow and try in chat" is clicked again before the try ends', async () => {
            await openExample(CHAT_READY_EXAMPLE);
            const saveAndTry = await vi.waitFor(() => {
                harness.detectChanges();
                const control = controlNamed('Save as flow and try in chat');
                expect(control, 'Save as flow and try in chat').toBeDefined();
                return control!;
            });

            saveAndTry.click();
            harness.detectChanges();
            saveAndTry.click();
            harness.detectChanges();

            expect(http.match({ method: 'GET', url: SAVE_OPTIONS_URL })).toHaveLength(1);
        });
    });
});
