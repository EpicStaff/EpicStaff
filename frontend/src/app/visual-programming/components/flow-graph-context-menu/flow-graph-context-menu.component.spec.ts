import { OverlayContainer } from '@angular/cdk/overlay';
import { TestBed } from '@angular/core/testing';

import { GetGraphLightRequest } from '../../../features/flows/models/graph.model';
import { FlowGraphContextMenuComponent } from './flow-graph-context-menu.component';

const createFlow = (id: number, name: string): GetGraphLightRequest => ({
    id,
    uuid: `uuid-${id}`,
    name,
    description: '',
});

describe('FlowGraphContextMenuComponent', () => {
    // jsdom has no ResizeObserver; the tooltip that shows only for a cut-short name needs one.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    // A flow cannot hold itself as a subflow.
    it('offers every flow but the one being edited as a subflow', async () => {
        const fixture = TestBed.createComponent(FlowGraphContextMenuComponent);
        fixture.componentRef.setInput('position', { x: 0, y: 0 });
        fixture.componentRef.setInput('currentFlowId', 1);
        fixture.componentRef.setInput('availableFlows', [createFlow(1, 'Current flow'), createFlow(2, 'Other flow')]);
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
        const overlayElement = TestBed.inject(OverlayContainer).getContainerElement();

        overlayElement.querySelectorAll<HTMLButtonElement>('.menu-header button')[1].click();
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();

        const flowNames = Array.from(overlayElement.querySelectorAll('app-flows-menu .flow-name'), (element) =>
            element.textContent?.trim()
        );
        expect(flowNames).toEqual(['Other flow']);
    });
});
