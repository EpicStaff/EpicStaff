import { NgStyle } from '@angular/common';
import { Component, computed, inject, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { FFlowModule } from '@foblex/flow';
import { NODE_COLORS, NODE_ICONS } from '@shared/models';

import { ClickOrDragDirective } from '../../../core/directives/click-or-drag.directive';
import { getNodeTitle } from '../../../core/enums/node-title.util';
import { showsNodeNumber } from '../../../core/helpers/node-number.util';
import { HUMAN_APPROVAL_HEADER_HEIGHT, HUMAN_APPROVAL_ROW_HEIGHT } from '../../../core/helpers/node-size.util';
import { buildNodeWarningChip, NodeWarningChip } from '../../../core/helpers/node-warning-badge.util';
import { HumanApprovalNodeModel } from '../../../core/models/node.model';
import { CustomPortId, ViewPort } from '../../../core/models/port.model';
import { FlowService } from '../../../services/flow.service';
import { FlowDiffStateService } from '../../../services/flow-diff-state.service';
import { FlowReadOnlyService } from '../../../services/flow-readonly.service';
import { FlowSettingsService } from '../../../services/flow-settings.service';

type OutcomeRowDiff = 'added' | 'removed' | null;

const ROW_DIFF_LABELS: Record<NonNullable<OutcomeRowDiff>, string> = {
    added: 'Restore adds this output',
    removed: 'Restore removes this output',
};

/** Drawn like a Decision Table: a header, then one row per output with its port on the row's right edge. */
@Component({
    selector: 'app-human-approval-node',
    templateUrl: './human-approval-node.component.html',
    styleUrls: ['../decision-table-node/decision-table-node.component.scss', './human-approval-node.component.scss'],
    imports: [ClickOrDragDirective, FFlowModule, NgStyle, MatTooltip],
})
export class HumanApprovalNodeComponent {
    readonly node = input.required<HumanApprovalNodeModel>();
    readonly actualClick = output<void>();

    protected readonly inputPort = computed(() => this.node().ports?.find((port) => port.port_type === 'input'));
    /** In port order, which is also the order `getPortPosition` places them in. */
    protected readonly outputPorts = computed(() =>
        (this.node().ports ?? []).filter((port) => port.port_type === 'output')
    );
    protected readonly title = computed(() => getNodeTitle(this.node()));
    protected readonly isNumberedNode = computed(() => showsNodeNumber(this.node()));
    protected readonly isNodeNumberPinned = computed(
        () => this.isNumberedNode() && this.flowSettings.alwaysShowNodeNumbers()
    );
    /** Settings the node can be saved without, but cannot run well without. They never block a save. */
    protected readonly warningBadge = computed<NodeWarningChip | null>(() => {
        const data = this.node().data;
        const warnings: { label: string; tooltip: string }[] = [];
        if ((data.approver_user_ids?.length ?? 0) === 0 && (data.approvers?.length ?? 0) === 0) {
            warnings.push({ label: 'No approvers', tooltip: 'Add at least one approver in the node panel.' });
        }
        if (!data.message?.trim()) {
            warnings.push({ label: 'No message', tooltip: 'Write the message approvers read in the node panel.' });
        }
        if (warnings.length >= 2) return buildNodeWarningChip(warnings.map((warning) => warning.tooltip));
        return warnings.length === 1 ? { ...warnings[0], tooltipClass: '' } : null;
    });

    protected readonly isReadOnly = inject(FlowReadOnlyService).isReadOnly;
    protected readonly nodeColors = NODE_COLORS;
    protected readonly nodeIcons = NODE_ICONS;
    protected readonly headerHeightPx = HUMAN_APPROVAL_HEADER_HEIGHT;
    protected readonly rowHeightPx = HUMAN_APPROVAL_ROW_HEIGHT;

    private readonly flowService = inject(FlowService);
    private readonly flowSettings = inject(FlowSettingsService);
    private readonly flowDiffState = inject(FlowDiffStateService);

    protected getPortConnections(portId: CustomPortId): CustomPortId[] {
        return this.flowService.portConnectionsMap()[portId] ?? ['__none__'];
    }

    /** On a version diff canvas: whether a restore adds or removes the output's row. */
    protected rowDiff(port: ViewPort): OutcomeRowDiff {
        if (!this.flowDiffState.isActive()) return null;
        if (this.flowDiffState.isVersionOnlyPort(port.id)) return 'added';
        if (this.flowDiffState.isCurrentOnlyRoutePort(port.id)) return 'removed';
        return null;
    }

    protected rowDiffLabel(diff: OutcomeRowDiff): string | null {
        return diff ? ROW_DIFF_LABELS[diff] : null;
    }

    protected onEditClick(): void {
        this.actualClick.emit();
    }
}
