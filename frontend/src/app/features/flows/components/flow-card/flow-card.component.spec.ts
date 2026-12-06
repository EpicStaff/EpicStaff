import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GetGraphLightRequest } from '../../models/graph.model';
import { FlowsStorageService } from '../../services/flows-storage.service';
import { LabelsStorageService } from '../../services/labels-storage.service';
import { FlowCardAction, FlowCardComponent } from './flow-card.component';

const PAYROLL_ID = 7;

const PARENT: GetGraphLightRequest = {
    id: 1,
    uuid: 'u-1',
    name: 'Billing',
    description: '',
    subflows: [{ id: PAYROLL_ID, name: 'Payroll', description: '' }],
    entity_actions_allowed: [ActionCode.Read, ActionCode.Use, ActionCode.Update, ActionCode.Export, ActionCode.Delete],
};

// jsdom has no ResizeObserver; the overflow tooltip directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

let fixture: ComponentFixture<FlowCardComponent>;
let emitted: FlowCardAction[];

/** The card with its subflows shown; `visibleFlows` is the caller's flow list. The role grants everything. */
function renderExpanded(visibleFlows: GetGraphLightRequest[], flow: GetGraphLightRequest = PARENT): HTMLElement {
    TestBed.configureTestingModule({
        providers: [
            { provide: PermissionsService, useValue: { can: () => true } },
            { provide: FlowsStorageService, useValue: { flows: signal(visibleFlows) } },
            { provide: LabelsStorageService, useValue: { labels: signal([]) } },
        ],
    });
    fixture = TestBed.createComponent(FlowCardComponent);
    fixture.componentRef.setInput('flow', flow);
    emitted = [];
    fixture.componentInstance.action.subscribe((action) => emitted.push(action));
    fixture.detectChanges();
    host().querySelector<HTMLElement>('.card-actions app-button button')!.click();
    fixture.detectChanges();
    return host();
}

function host(): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function subflowRow(): HTMLElement {
    return host().querySelector<HTMLElement>('.subflow-item')!;
}

function openSubflowMenu(): string[] {
    subflowRow().querySelector<HTMLButtonElement>('.menu-button')!.click();
    fixture.detectChanges();
    return [...subflowRow().querySelectorAll('.context-menu .menu-item')].map((item) => item.textContent!.trim());
}

describe('FlowCardComponent subflow rows', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('offers only what the subflow itself allows, not what the role grants', () => {
        renderExpanded([
            PARENT,
            { ...PARENT, id: PAYROLL_ID, name: 'Payroll', entity_actions_allowed: [ActionCode.Read] },
        ]);

        // "Who has access" needs only View on the subflow (and Roles Read, which the role grants).
        expect(openSubflowMenu()).toEqual(['View sessions', 'Copy', 'View details', 'Who has access']);
    });

    it("hands the subflow's own actions on to what its menu opens (its sessions dialog)", () => {
        renderExpanded([
            PARENT,
            { ...PARENT, id: PAYROLL_ID, name: 'Payroll', entity_actions_allowed: [ActionCode.Read] },
        ]);
        openSubflowMenu();

        [...subflowRow().querySelectorAll<HTMLElement>('.context-menu .menu-item')]
            .find((item) => item.textContent!.trim() === 'View sessions')!
            .click();

        expect(
            emitted.map(({ action, flow }) => ({ action, id: flow.id, actions: flow.entity_actions_allowed }))
        ).toEqual([{ action: 'viewSessions', id: PAYROLL_ID, actions: [ActionCode.Read] }]);
    });

    it('shows no menu on a subflow missing from the flow list (hidden from the user)', () => {
        renderExpanded([PARENT]);

        expect(subflowRow().textContent).toContain('Payroll');
        expect(subflowRow().querySelector('app-flow-menu')).toBeNull();
    });
    describe('a subflow the user cannot view (its name only, a null id)', () => {
        const WITH_HIDDEN_SUBFLOW: GetGraphLightRequest = { ...PARENT, subflows: [{ id: null, name: 'Salaries' }] };

        it('is listed by name with a lock, without an id, a description or a menu', () => {
            renderExpanded([WITH_HIDDEN_SUBFLOW], WITH_HIDDEN_SUBFLOW);

            expect(subflowRow().textContent).toContain('Salaries');
            expect(subflowRow().querySelector(`[aria-label="You don't have access to this flow"]`)).not.toBeNull();
            expect(subflowRow().textContent).not.toContain('ID');
            expect(subflowRow().textContent).not.toContain('No description provided.');
            expect(subflowRow().querySelector('app-flow-menu')).toBeNull();
        });

        it('opens nothing when clicked', () => {
            renderExpanded([WITH_HIDDEN_SUBFLOW], WITH_HIDDEN_SUBFLOW);
            const opened: GetGraphLightRequest[] = [];
            fixture.componentInstance.cardClick.subscribe((flow) => opened.push(flow));

            subflowRow().click();

            expect(opened).toEqual([]);
        });
    });
});
