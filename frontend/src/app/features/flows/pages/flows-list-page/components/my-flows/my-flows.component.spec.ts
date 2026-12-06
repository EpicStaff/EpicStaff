import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { AuthorshipDetailsDialogService } from '@shared/components';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { ToastService } from '../../../../../../services/notifications';
import { GetGraphLightRequest } from '../../../../models/graph.model';
import { FlowsApiService } from '../../../../services/flows-api.service';
import { LabelsStorageService } from '../../../../services/labels-storage.service';
import { RunGraphService } from '../../../../services/run-graph-session.service';
import { MyFlowsComponent } from './my-flows.component';

const FLOW: GetGraphLightRequest = { id: 337, uuid: 'flow-337', name: 'Test Flow 1', description: '' };

// jsdom has no ResizeObserver; the "Last modified" strip measures itself with one.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

interface Rendered {
    fixture: ComponentFixture<MyFlowsComponent>;
    host: HTMLElement;
    getGraphsLight: ReturnType<typeof vi.fn>;
    copyGraph: ReturnType<typeof vi.fn>;
}

function render(flows: GetGraphLightRequest[] = [FLOW]): Rendered {
    const getGraphsLight = vi.fn(() => of(flows));
    const copyGraph = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            { provide: FlowsApiService, useValue: { getGraphsLight, copyGraph } },
            { provide: LabelsStorageService, useValue: { labels: signal([]), activeLabelFilter: signal('all') } },
            { provide: AuthorshipDetailsDialogService, useValue: { open: vi.fn() } },
            { provide: PermissionsService, useValue: { can: () => true } },
            { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn() } },
            { provide: RunGraphService, useValue: {} },
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
        ],
    });
    const fixture = TestBed.createComponent(MyFlowsComponent);
    // The first pass loads the flows, the second renders their cards.
    fixture.detectChanges();
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, getGraphsLight, copyGraph };
}

function chooseCardMenuItem({ fixture, host }: Rendered, label: string): void {
    host.querySelector<HTMLButtonElement>('.flow-card .card-main .menu-button')!.click();
    fixture.detectChanges();
    Array.from(host.querySelectorAll<HTMLElement>('.context-menu .menu-item'))
        .find((menuItem) => menuItem.textContent?.trim() === label)!
        .click();
    fixture.detectChanges();
}

describe('MyFlowsComponent copy action', () => {
    /** Chooses Copy on the card; the name dialog answers with `answer` (undefined: the user closed it). */
    function copyWithName(rendered: Rendered, answer: string | undefined): void {
        // Spy on the Dialog instance the component actually injected (DialogModule provides its own).
        vi.spyOn(rendered.fixture.debugElement.injector.get(Dialog), 'open').mockReturnValue({
            closed: of(answer),
        } as unknown as DialogRef<unknown, unknown>);
        chooseCardMenuItem(rendered, 'Copy');
    }

    it('copies under the name entered, trimmed, and reloads the list', () => {
        const rendered = render();
        rendered.copyGraph.mockReturnValue(of({ id: 400, name: 'Test Flow 1 #2' }));
        const loadsBefore = rendered.getGraphsLight.mock.calls.length;

        copyWithName(rendered, '  Test Flow 1  ');

        expect(rendered.copyGraph).toHaveBeenCalledExactlyOnceWith(337, 'Test Flow 1');
        expect(rendered.getGraphsLight).toHaveBeenCalledTimes(loadsBefore + 1);
    });

    it.each([
        ['closed', undefined],
        ['left blank', '   '],
    ])('copies nothing when the name dialog is %s', (_case, answer) => {
        const rendered = render();

        copyWithName(rendered, answer);

        expect(rendered.copyGraph).not.toHaveBeenCalled();
    });
});

describe('MyFlowsComponent export action', () => {
    function overlayElement(): HTMLElement {
        return TestBed.inject(OverlayContainer).getContainerElement();
    }

    function clickDialogButton(fixture: ComponentFixture<MyFlowsComponent>, label: string): void {
        [...overlayElement().querySelectorAll<HTMLButtonElement>('[role="dialog"] button')]
            .find((button) => button.textContent?.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    it.each([
        ['left ticked', false, true],
        ['cleared', true, false],
    ])(
        'exports the flow with include_knowledge matching the knowledge box %s',
        (_case, clearKnowledge, includeKnowledge) => {
            const rendered = render();

            chooseCardMenuItem(rendered, 'Export');
            if (clearKnowledge) {
                const option = [...overlayElement().querySelectorAll('label')].find((label) =>
                    label.textContent?.includes('Include knowledge data')
                );
                option!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
                rendered.fixture.detectChanges();
            }
            clickDialogButton(rendered.fixture, 'Export');

            const start = TestBed.inject(HttpTestingController).expectOne('/api/graphs/export-jobs/');
            expect(start.request.body).toEqual({ ids: [FLOW.id], include_knowledge: includeKnowledge });
        }
    );

    it('exports nothing on Cancel', () => {
        const rendered = render();

        chooseCardMenuItem(rendered, 'Export');
        clickDialogButton(rendered.fixture, 'Cancel');

        TestBed.inject(HttpTestingController).expectNone('/api/graphs/export-jobs/');
    });
});

describe('MyFlowsComponent subflow the user cannot see', () => {
    // A subflow missing from the caller's flow list is one they cannot see: its row is listed by name only.
    it('lists it by name and offers no menu on it', () => {
        const { fixture, host } = render([
            {
                ...FLOW,
                subflows: [{ id: 366, name: 'Subflow 1', description: '', updated_at: '2026-09-01T10:00:00Z' }],
            },
        ]);
        const flowCard = host.querySelector<HTMLElement>('.flow-card')!;
        flowCard.querySelector<HTMLElement>('.card-actions app-button')!.click();
        fixture.detectChanges();

        expect(flowCard.querySelector('.subflow-item')?.textContent).toContain('Subflow 1');
        expect(flowCard.querySelector('.subflow-item .menu-button')).toBeNull();
    });
});
