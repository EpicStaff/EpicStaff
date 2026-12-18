// Pins the example canvas page at /flows/templates/:slug: a removed example and any other load failure show their own
// states, without "Save as flow".
// Component layer: the page behind its route, the backend played by HttpTestingController.
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { provideLoadedExecutionTimeoutLimits } from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { FlowGraphComponent } from '../../../../visual-programming/flow-graph/flow-graph.component';
import { ExampleFlowPageComponent } from './example-flow-page.component';

const DETAIL_URL = '/api/example-flows/triage/';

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

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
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
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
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
});
