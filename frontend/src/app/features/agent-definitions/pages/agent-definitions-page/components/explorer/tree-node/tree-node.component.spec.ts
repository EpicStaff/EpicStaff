import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { AgentDefinition } from '../../../../../models/agent-definition.model';
import { Surface } from '../../../../../models/surface.model';
import { BranchTreeNode } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../../../../services/explorer-tool-actions.service';
import { ExplorerToolsStore } from '../../../../../services/explorer-tools-store.service';
import { SurfaceDragService } from '../../../../../services/surface-drag.service';
import { ExplorerMultiSelection } from '../../../../../utils/explorer-multi-selection';
import { ExplorerTreeMenuOpenEvent, TreeNodeComponent } from './tree-node.component';

const AGENT_NODE: BranchTreeNode = { kind: 'agent', agentId: 3, label: 'CV Processor', children: [] };

describe('TreeNodeComponent row menu', () => {
    it('offers a user who can only read agents nothing but View details', () => {
        const readOnly = (_resource: ResourceCode, action: ActionCode): boolean => action === ActionCode.Read;
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { can: readOnly } },
                { provide: SurfaceDragService, useValue: { isDragging: signal(false) } },
                // Agent rows only: the Tools section's store and actions are never reached.
                { provide: ExplorerToolsStore, useValue: {} },
                { provide: ExplorerToolActionsService, useValue: {} },
                {
                    provide: AgentsPageStore,
                    useValue: {
                        surfaces: signal<Surface[]>([]),
                        agents: signal<AgentDefinition[]>([]),
                        agentMultiSelection: new ExplorerMultiSelection(() => []),
                        surfaceMultiSelection: new ExplorerMultiSelection(() => []),
                        agentExportMode: signal(false),
                        selectedAgentIds: signal(new Set<number>()),
                        toggleAgentSelection: () => undefined,
                    },
                },
            ],
        });
        // The overflow tooltip needs ResizeObserver, which jsdom lacks.
        TestBed.overrideComponent(TreeNodeComponent, { remove: { imports: [TooltipOnOverflowDirective] } });
        const fixture = TestBed.createComponent(TreeNodeComponent);
        fixture.componentRef.setInput('node', AGENT_NODE);
        const opened: ExplorerTreeMenuOpenEvent[] = [];
        fixture.componentInstance.menuOpen.subscribe((event) => opened.push(event));
        fixture.detectChanges();

        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.row__hover-btn')!.click();

        expect(opened.map((event) => event.items.map((item) => item.label))).toEqual([['View details']]);
    });
});

describe('TreeNodeComponent agent export selection', () => {
    it('ticks the agent once when its checkbox is clicked', () => {
        const selectedAgentIds = signal(new Set<number>());
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: SurfaceDragService, useValue: { isDragging: signal(false) } },
                // Agent rows only: the Tools section's store and actions are never reached.
                { provide: ExplorerToolsStore, useValue: {} },
                { provide: ExplorerToolActionsService, useValue: {} },
                {
                    provide: AgentsPageStore,
                    useValue: {
                        surfaces: signal<Surface[]>([]),
                        agents: signal<AgentDefinition[]>([]),
                        agentMultiSelection: new ExplorerMultiSelection(() => []),
                        surfaceMultiSelection: new ExplorerMultiSelection(() => []),
                        agentExportMode: signal(true),
                        selectedAgentIds,
                        // Toggles like the real store.
                        toggleAgentSelection: (id: number) =>
                            selectedAgentIds.update((ids) => {
                                const next = new Set(ids);
                                if (next.has(id)) next.delete(id);
                                else next.add(id);
                                return next;
                            }),
                    },
                },
            ],
        });
        TestBed.overrideComponent(TreeNodeComponent, { remove: { imports: [TooltipOnOverflowDirective] } });
        const fixture = TestBed.createComponent(TreeNodeComponent);
        fixture.componentRef.setInput('node', AGENT_NODE);
        fixture.detectChanges();
        const checkbox = (): HTMLInputElement =>
            (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
                '.row__check input[type="checkbox"]'
            )!;

        checkbox().click();
        fixture.detectChanges();

        expect([...selectedAgentIds()]).toEqual([3]);
        expect(checkbox().checked).toBe(true);
    });
});
