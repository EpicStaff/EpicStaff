import { CommonModule } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GraphSessionLight, SessionTrigger } from '../../services/flows-sessions.service';
import { FlowSessionTypeFilterDropdownComponent } from './flow-session-type-filter-dropdown.component';
import { FlowSessionsTableComponent } from './flow-sessions-table.component';

function session(id: number, trigger: SessionTrigger | null): GraphSessionLight {
    return {
        id,
        graph_id: 3,
        graph_name: 'Orders',
        status: GraphSessionStatus.ENDED,
        status_updated_at: '2026-10-01T10:00:00Z',
        created_at: '2026-10-01T10:00:00Z',
        finished_at: '2026-10-01T10:01:00Z',
        trigger,
    };
}

function webhookTrigger(isTestRun: boolean): SessionTrigger {
    return { trigger_type: 'webhook', trigger_id: 1, is_test_run: isTestRun };
}

function render(sessions: GraphSessionLight[]): ComponentFixture<FlowSessionsTableComponent> {
    const fixture = TestBed.createComponent(FlowSessionsTableComponent);
    fixture.componentRef.setInput('sessions', sessions);
    fixture.detectChanges();
    return fixture;
}

describe('FlowSessionsTableComponent stop button', () => {
    function renderRunningSession(canRun: boolean): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            canRun && resource === ResourceCode.Flows && action === ActionCode.Use,
                        canAny: () => false,
                    } as unknown as PermissionsService,
                },
            ],
        });
        TestBed.overrideComponent(FlowSessionsTableComponent, {
            set: {
                imports: [CommonModule, HasPermissionDirective, FlowSessionTypeFilterDropdownComponent, UserDatePipe],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const running = { ...session(4, webhookTrigger(false)), status: GraphSessionStatus.RUNNING };
        return render([running]).nativeElement as HTMLElement;
    }

    it.each([
        ['offers Stop on a running session to a user who can run flows', true, 1],
        ['hides Stop from a user who cannot run flows', false, 0],
    ])('%s', (_case, canRun, stopButtons) => {
        expect(renderRunningSession(canRun).querySelectorAll('app-stop-button')).toHaveLength(stopButtons);
    });
});
