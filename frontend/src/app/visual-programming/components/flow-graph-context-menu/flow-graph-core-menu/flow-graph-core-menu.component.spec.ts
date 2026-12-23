import { provideHttpClient } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';

import { CreateNodeRequest } from '../../../core/models/node-creation.types';
import { FlowService } from '../../../services/flow.service';
import { mapGraphDtoToFlowModel } from '../../../utils/load/map-graph-dto-to-flow-model';
import { liveGraph } from '../../../utils/testing/live-graph.fixture';
import {
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../../../utils/testing/permissions.fixture';
import { FlowGraphCoreMenuComponent } from './flow-graph-core-menu.component';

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

describe('FlowGraphCoreMenuComponent', () => {
    let fixture: ComponentFixture<FlowGraphCoreMenuComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({ providers: [provideHttpClient()] });
        grantPermissions({
            [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE,
            [ResourceCode.Files]: [ActionCode.Read],
            [ResourceCode.Memberships]: [ActionCode.Read],
        });
        fixture = TestBed.createComponent(FlowGraphCoreMenuComponent);
        fixture.detectChanges();
    });

    function itemLabels(): (string | undefined)[] {
        return Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('li .menu-group__item-label')).map(
            (element) => element.textContent?.trim()
        );
    }

    function itemNamed(label: string): HTMLElement | undefined {
        return Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('li .menu-item')).find(
            (item) => item.querySelector('.menu-group__item-label')?.textContent?.trim() === label
        );
    }

    it('adds a clicked node by its type, and adds no second End once the flow has one', () => {
        const emitted: CreateNodeRequest[] = [];
        fixture.componentInstance.nodeSelected.subscribe((value) => emitted.push(value));
        itemNamed('Agent Node')?.click();

        TestBed.inject(FlowService).setFlow(mapGraphDtoToFlowModel(liveGraph));
        fixture.detectChanges();
        itemNamed('End')?.click();

        expect(emitted).toEqual([{ type: NodeType.AGENT }]);
    });

    it('hides trigger and Human approval nodes from a user who may not run flows and file nodes from one without Files:Read', () => {
        const gated = [
            'Schedule Trigger',
            'Webhook Trigger',
            'Telegram Trigger',
            'Human approval',
            'File Extractor',
            'Audio to text',
        ];
        expect(itemLabels()).toEqual(expect.arrayContaining(gated));

        grantPermissions({
            [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE,
            [ResourceCode.Files]: [ActionCode.Create],
            [ResourceCode.Memberships]: [ActionCode.Read],
        });
        fixture.detectChanges();

        expect(itemLabels().filter((label) => gated.includes(label ?? ''))).toEqual([]);
        expect(itemLabels()).toEqual(expect.arrayContaining(['Python Node', 'Agent Node', 'End']));
    });
});
