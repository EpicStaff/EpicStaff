import { DIALOG_DATA } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { ActionCode, GraphSessionStatus } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { GraphDto } from '../../models/graph.model';
import { GraphSessionLight } from '../../services/flows-sessions.service';
import { FlowSessionsListComponent } from './flow-sessions-list.component';

const FLOW_ID = 7;

function session(id: number): GraphSessionLight {
    return {
        id,
        graph_id: FLOW_ID,
        graph_name: 'Orders',
        // finished, so the list does not start polling for status updates
        status: GraphSessionStatus.ENDED,
        status_updated_at: '2026-10-01T10:00:00Z',
        created_at: '2026-10-01T10:00:00Z',
        finished_at: '2026-10-01T10:01:00Z',
        trigger: null,
    };
}

// jsdom has no ResizeObserver; the confirmation dialog's buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('FlowSessionsListComponent', () => {
    let fixture: ComponentFixture<FlowSessionsListComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true } as unknown as PermissionsService,
                },
                { provide: DIALOG_DATA, useValue: { flow: { id: FLOW_ID, name: 'Orders' } as GraphDto } },
                provideFakeDialogRef(),
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(FlowSessionsListComponent);
        fixture.detectChanges();
        respondWithSessions([session(1), session(2), session(3)]);
    });

    afterEach(() => {
        fixture.destroy();
        vi.unstubAllGlobals();
        http.verify();
    });

    function respondWithSessions(sessions: GraphSessionLight[]): void {
        fixture.detectChanges();
        http.expectOne((request) => request.method === 'GET' && request.url === '/api/sessions/').flush({
            count: sessions.length,
            results: sessions,
        });
        fixture.detectChanges();
    }

    function tickSession(id: number): void {
        const checkbox = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            `#session-checkbox-${id} input`
        );
        checkbox!.click();
        fixture.detectChanges();
    }

    function clickDeleteSelected(): void {
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.delete-btn')!.click();
        fixture.detectChanges();
    }

    function clickRowDelete(id: number): void {
        const row = (fixture.nativeElement as HTMLElement).querySelector(`#session-checkbox-${id}`)!.closest('tr')!;
        row.querySelector<HTMLButtonElement>('button[aria-label="Delete session"]')!.click();
        fixture.detectChanges();
    }

    function confirmationDialog(): HTMLElement | null {
        return document.querySelector<HTMLElement>('.dialog-container');
    }

    function clickDialogButton(selector: '.confirm-button' | '.cancel-button'): void {
        confirmationDialog()!.querySelector<HTMLButtonElement>(`${selector} button`)!.click();
        fixture.detectChanges();
    }

    it('deletes the ticked sessions only after the user confirms, and sends nothing on cancel', () => {
        tickSession(1);
        tickSession(3);
        clickDeleteSelected();
        clickDialogButton('.cancel-button');
        http.expectNone((request) => request.url === '/api/sessions/bulk_delete/');

        clickDeleteSelected();
        expect(
            confirmationDialog()!.querySelector('h1, h2, h3, h4, h5, h6, [role="heading"]')!.textContent!.trim()
        ).toContain('2 sessions');
        http.expectNone((request) => request.url === '/api/sessions/bulk_delete/');
        clickDialogButton('.confirm-button');

        const request = http.expectOne(
            (candidate) => candidate.method === 'POST' && candidate.url === '/api/sessions/bulk_delete/'
        );
        expect(request.request.body).toEqual({ ids: [1, 3] });
        request.flush({ deleted: 2, ids: [1, 3] });
        respondWithSessions([session(2)]);
    });

    it('deletes a single session from its row only after the user confirms', () => {
        clickRowDelete(3);
        http.expectNone((request) => request.url === '/api/sessions/bulk_delete/');

        clickDialogButton('.confirm-button');

        const request = http.expectOne(
            (candidate) => candidate.method === 'POST' && candidate.url === '/api/sessions/bulk_delete/'
        );
        expect(request.request.body).toEqual({ ids: [3] });
        request.flush({ deleted: 1, ids: [3] });
        respondWithSessions([session(1), session(2)]);
    });

    it('reloads only test runs when the user filters the Type column to Test', () => {
        const typeHeader = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('th.col-type')!;
        typeHeader.querySelector<HTMLButtonElement>('.dropdown-toggle')!.click();
        fixture.detectChanges();
        Array.from(typeHeader.querySelectorAll<HTMLElement>('li.group-item'))
            .find((option) => option.textContent?.trim() === 'Test')!
            .click();
        fixture.detectChanges();
        typeHeader.querySelector<HTMLButtonElement>('.save-btn')!.click();
        fixture.detectChanges();

        const request = http.expectOne((candidate) => candidate.method === 'GET' && candidate.url === '/api/sessions/');
        expect(request.request.params.get('is_test_run')).toBe('true');
        request.flush({ count: 0, results: [] });
    });

    it('exports the whole flow as JSON with nothing ticked, and the ticked sessions in the chosen format', () => {
        const host = fixture.nativeElement as HTMLElement;
        const expectExportJob = (): TestRequest =>
            http.expectOne((request) => request.method === 'POST' && request.url === '/api/sessions/export-jobs/');

        host.querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__main')!.click();
        fixture.detectChanges();
        const wholeFlow = expectExportJob();
        expect(wholeFlow.request.body).toEqual({ graph_id: FLOW_ID, export_format: 'json' });
        wholeFlow.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
        fixture.detectChanges();

        tickSession(1);
        tickSession(3);
        host.querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__chevron')!.click();
        fixture.detectChanges();
        // the format list opens in an overlay attached to the document body
        Array.from(document.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item'))
            .find((item) => item.textContent?.trim() === 'Export as CSV')!
            .click();
        fixture.detectChanges();

        expect(expectExportJob().request.body).toEqual({ ids: [1, 3], export_format: 'csv' });
    });
});

@Component({ template: '' })
class SessionPageStubComponent {}

describe('FlowSessionsListComponent started-by link', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('opens the session that started a dispatched one', async () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([{ path: 'graph/:graphId/session/:sessionId', component: SessionPageStubComponent }]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true } as unknown as PermissionsService,
                },
                { provide: DIALOG_DATA, useValue: { flow: { id: FLOW_ID, name: 'Orders' } as GraphDto } },
                provideFakeDialogRef(),
            ],
        });
        const http = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(FlowSessionsListComponent);
        fixture.detectChanges();
        const dispatched: GraphSessionLight = {
            ...session(5),
            trigger: {
                trigger_type: 'dispatched_by_flow',
                trigger_id: 12,
                triggered_by_session_graph_id: 3,
                triggered_by_session_graph_name: 'Parent flow',
            },
        };
        http.expectOne((request) => request.url === '/api/sessions/').flush({ count: 1, results: [dispatched] });
        fixture.detectChanges();

        const link = (fixture.nativeElement as HTMLElement).querySelector<HTMLAnchorElement>('a.trigger-link')!;
        expect(link.getAttribute('href')).toBe('/graph/3/session/12');
        const label = link.querySelector('.status-badge__label')?.textContent ?? '';
        expect(label).toContain('Parent flow');
        expect(label).toContain('#12');

        link.click();
        await fixture.whenStable();

        expect(TestBed.inject(Router).url).toBe('/graph/3/session/12');
        fixture.destroy();
    });
});

describe('FlowSessionsListComponent actions follow the flow', () => {
    afterEach(() => vi.unstubAllGlobals());

    /** `roleCan` answers every type-level question; the flow's own actions decide where it carries them. */
    function render(entityActions: ActionCode[] | undefined, roleCan: boolean): HTMLElement {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: PermissionsService,
                    useValue: { can: () => roleCan, canAny: () => roleCan } as unknown as PermissionsService,
                },
                {
                    provide: DIALOG_DATA,
                    useValue: {
                        flow: { id: FLOW_ID, name: 'Orders', entity_actions_allowed: entityActions } as GraphDto,
                    },
                },
                provideFakeDialogRef(),
            ],
        });
        const fixture = TestBed.createComponent(FlowSessionsListComponent);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .match(() => true)
            .forEach((request) => request.flush({ count: 1, results: [session(1)] }));
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        ['the flow allows Export, the role does not', [ActionCode.Read, ActionCode.Export], false, true],
        ['the flow allows only View, the role allows everything', [ActionCode.Read], true, false],
        ['the flow came without its actions: the role decides', undefined, true, true],
    ])('offers Export when %s', (_case, entityActions, roleCan, offered) => {
        const host = render(entityActions, roleCan);

        expect(host.querySelector('app-action-dropdown-button') !== null).toBe(offered);
    });
});
