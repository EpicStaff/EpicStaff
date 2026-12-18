import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, forwardRef, inject, input, signal, viewChild } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { AppSvgIconComponent, ButtonComponent, SpinnerComponent } from '@shared/components';
import { ResizableSidebarDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { HttpStatus } from '@shared/models';
import { SidebarWidthOptions, SidebarWidthService } from '@shared/services';
import { formatNodeLabel, pluralize } from '@shared/utils';
import { MarkdownComponent } from 'ngx-markdown';

import {
    SHORTCUTS_MODAL_HEIGHT_PX,
    ShortcutsModalComponent,
} from '../../../../pages/flows-page/components/flow-visual-programming/components/shortcuts-modal/shortcuts-modal.component';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { FlowModel } from '../../../../visual-programming/core/models/flow.model';
import {
    FLOW_EDITOR_EXAMPLE,
    FlowEditorExample,
} from '../../../../visual-programming/core/providers/flow-editor-example.token';
import { FLOW_EDITOR_PREVIEW } from '../../../../visual-programming/core/providers/flow-editor-preview.token';
import { FLOW_EDITOR_STATE_PROVIDERS } from '../../../../visual-programming/core/providers/flow-editor-state.providers';
import { FlowGraphComponent } from '../../../../visual-programming/flow-graph/flow-graph.component';
import { buildPreviewFlowModel } from '../../../../visual-programming/utils/load';
import {
    SaveExampleAsFlowDialogComponent,
    SaveExampleAsFlowDialogData,
} from '../../components/save-example-as-flow-dialog/save-example-as-flow-dialog.component';
import { ExampleAgentSummary, ExampleFlowDetail } from '../../models/example-flow.model';
import { ExampleFlowsApiService } from '../../services/example-flows-api.service';
import { exampleSaveRefusal } from '../../utils/example-save-refusal.util';

const SHORTCUTS_SCREEN_MARGIN_PX = 16;
const SHORTCUTS_ANCHOR_GAP_PX = 8;
/** One shared empty set, so clearing an already clear highlight does not notify the canvas. */
const NO_NODE_UUIDS: ReadonlySet<string> = new Set();

const AGENTS_PANEL_WIDTH_KEY = 'example-agents-panel';
/** The main navigation's icons-only width: a rail around the 28px toggle. */
const AGENTS_PANEL_COLLAPSED_WIDTH = 60;
const AGENTS_PANEL_MIN_WIDTH = 240;
const AGENTS_PANEL_WIDTH_OPTIONS = {
    defaultWidth: 320,
    minWidth: AGENTS_PANEL_MIN_WIDTH,
    maxWidth: 480,
    collapse: {
        collapsedWidth: AGENTS_PANEL_COLLAPSED_WIDTH,
        collapseThreshold: (AGENTS_PANEL_COLLAPSED_WIDTH + AGENTS_PANEL_MIN_WIDTH) / 2,
    },
} as const satisfies SidebarWidthOptions;

interface AgentCard {
    agent: ExampleAgentSummary;
    /** Built once per card: moving focus inside a card hands the canvas the same set, which does not re-notify it. */
    nodeUuids: ReadonlySet<string>;
    /** "1 instruction · 2 tools"; a part with no items is left out. */
    summary: string;
    /** The canvas nodes that run the agent, in the agent's order; uuids with no node on the canvas are dropped. */
    usedIn: { nodeUuid: string; label: string }[];
}

@Component({
    selector: 'app-example-flow-page',
    imports: [
        RouterLink,
        MatTooltip,
        TooltipOnOverflowDirective,
        AppSvgIconComponent,
        ButtonComponent,
        SpinnerComponent,
        ResizableSidebarDirective,
        MarkdownComponent,
        FlowGraphComponent,
        ShortcutsModalComponent,
    ],
    // Its own flow-editor services: the root ones belong to the live editor.
    providers: [
        ...FLOW_EDITOR_STATE_PROVIDERS,
        { provide: FLOW_EDITOR_PREVIEW, useValue: true },
        // The page holds the loaded example, so it answers what the editor asks of one.
        { provide: FLOW_EDITOR_EXAMPLE, useExisting: forwardRef(() => ExampleFlowPageComponent) },
    ],
    templateUrl: './example-flow-page.component.html',
    styleUrl: './example-flow-page.component.scss',
})
export class ExampleFlowPageComponent implements FlowEditorExample {
    readonly slug = input.required<string>();

    private readonly flowGraph = viewChild(FlowGraphComponent);

    protected readonly detail = rxResource({
        params: () => this.slug(),
        stream: ({ params: slug }) => this.api.get(slug),
    });
    protected readonly isRemoved = computed(() => {
        const error = this.detail.error();
        return error instanceof HttpErrorResponse && error.status === HttpStatus.NotFound;
    });
    private readonly canvasBuild = computed<{ example: ExampleFlowDetail; flow: FlowModel } | 'failed' | null>(() => {
        if (!this.detail.hasValue()) return null;
        const example = this.detail.value();
        try {
            return { example, flow: buildPreviewFlowModel(example.flow, new Map(), []).flow };
        } catch (error) {
            console.error('Failed to build the example canvas', error);
            return 'failed';
        }
    });
    protected readonly shown = computed(() => {
        const build = this.canvasBuild();
        return build === 'failed' ? null : build;
    });
    protected readonly hasFailed = computed(
        () => (!!this.detail.error() && !this.isRemoved()) || this.canvasBuild() === 'failed'
    );
    readonly agentNamesByNodeUuid = computed<ReadonlyMap<string, string>>(
        () =>
            new Map(
                (this.shown()?.example.agents ?? []).flatMap((agent) =>
                    agent.node_uuids.map((nodeUuid) => [nodeUuid, agent.name] as const)
                )
            )
    );
    protected readonly agentCards = computed<AgentCard[]>(() => {
        const view = this.shown();
        if (!view) return [];
        const nodesByUuid = new Map(
            view.flow.nodes.flatMap((node) => (node.nodeUuid === null ? [] : [[node.nodeUuid, node] as const]))
        );
        return view.example.agents.map((agent) => ({
            agent,
            nodeUuids: new Set(agent.node_uuids),
            summary: [
                agent.instructions.length > 0
                    ? pluralize(agent.instructions.length, 'instruction', 'instructions')
                    : null,
                agent.tool_names.length > 0 ? pluralize(agent.tool_names.length, 'tool', 'tools') : null,
            ]
                .filter((part) => part !== null)
                .join(' · '),
            usedIn: agent.node_uuids.flatMap((nodeUuid) => {
                const node = nodesByUuid.get(nodeUuid);
                return node ? [{ nodeUuid, label: formatNodeLabel(node) }] : [];
            }),
        }));
    });
    // Apart, so the pointer leaving a card does not drop the highlight of the card holding focus, and the reverse.
    protected readonly hoveredCard = signal<AgentCard | null>(null);
    protected readonly focusedCard = signal<AgentCard | null>(null);
    // A collapsed panel removes its cards without a mouseleave, so collapsing clears the highlight here.
    readonly highlightedNodeUuids = computed(() =>
        this.isAgentsPanelCollapsed()
            ? NO_NODE_UUIDS
            : ((this.hoveredCard() ?? this.focusedCard())?.nodeUuids ?? NO_NODE_UUIDS)
    );
    protected readonly expandedInstructionIds = signal<ReadonlySet<string>>(new Set());
    protected readonly agentsPanelWidth = inject(SidebarWidthService).getWidth(
        AGENTS_PANEL_WIDTH_KEY,
        AGENTS_PANEL_WIDTH_OPTIONS
    );
    protected readonly isAgentsPanelCollapsed = computed(
        () => this.agentsPanelWidth() <= AGENTS_PANEL_WIDTH_OPTIONS.collapse.collapsedWidth
    );
    protected readonly agentsPanelToggleLabel = computed(() =>
        this.isAgentsPanelCollapsed() ? 'Expand agents panel' : 'Collapse agents panel'
    );
    protected readonly saveRefusal = computed(() => {
        const example = this.shown()?.example;
        return example ? exampleSaveRefusal(this.permissions, example) : null;
    });
    protected readonly shortcutsPosition = signal<{ top: number; left: number } | null>(null);

    readonly readOnlyMessage = 'This example is read-only. Save it as a flow to edit it.';
    protected readonly agentsPanelWidthKey = AGENTS_PANEL_WIDTH_KEY;
    protected readonly agentsPanelWidthOptions = AGENTS_PANEL_WIDTH_OPTIONS;

    private readonly api = inject(ExampleFlowsApiService);
    private readonly permissions = inject(PermissionsService);
    private readonly dialog = inject(Dialog);
    private readonly sidebarWidthService = inject(SidebarWidthService);

    protected toggleAgentsPanel(): void {
        this.sidebarWidthService.toggleCollapsed(AGENTS_PANEL_WIDTH_KEY, AGENTS_PANEL_WIDTH_OPTIONS);
    }

    protected focusNode(nodeUuid: string): void {
        this.flowGraph()?.focusNodeByUuid(nodeUuid);
    }

    protected toggleInstruction(instructionId: string): void {
        this.expandedInstructionIds.update((expanded) => {
            const next = new Set(expanded);
            if (!next.delete(instructionId)) next.add(instructionId);
            return next;
        });
    }

    protected onSaveAsFlow(): void {
        if (this.saveRefusal() !== null) return;
        this.dialog.open(SaveExampleAsFlowDialogComponent, {
            width: '560px',
            data: { slug: this.slug() } satisfies SaveExampleAsFlowDialogData,
        });
    }

    protected onToggleShortcuts(anchor: DOMRect): void {
        if (this.shortcutsPosition() !== null) {
            this.shortcutsPosition.set(null);
            return;
        }
        const lowestTop = window.innerHeight - SHORTCUTS_SCREEN_MARGIN_PX - SHORTCUTS_MODAL_HEIGHT_PX;
        this.shortcutsPosition.set({
            top: Math.max(SHORTCUTS_SCREEN_MARGIN_PX, Math.min(anchor.top, lowestTop)),
            left: anchor.right + SHORTCUTS_ANCHOR_GAP_PX,
        });
    }
}
