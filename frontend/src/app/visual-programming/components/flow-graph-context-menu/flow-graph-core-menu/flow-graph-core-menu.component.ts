import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { NODE_COLORS, NODE_ICONS, NodeType } from '@shared/models';

import { CREATE_FLOW_TOUR_ANCHORS } from '../../../../features/create-flow-tour/create-flow-tour-anchors';
import { MenuNodeType, NODE_MENU_GROUPS, NODE_MENU_LABELS } from '../../../core/constants/node-menu-groups';
import { EDITOR_ACTIONS, EditorAction, EditorActionId } from '../../../core/keymap/editor-actions';
import { formatChord } from '../../../core/keymap/key-chord.util';
import { CreateNodeRequest } from '../../../core/models/node-creation.types';
import { FlowService } from '../../../services/flow.service';
import { FlowReadOnlyService } from '../../../services/flow-readonly.service';
import { KeymapService } from '../../../services/keymap.service';

interface FlowGraphBlock {
    label: string;
    type: NodeType;
    icon: string;
    color: string;
    keyHint: string | null;
}

interface FlowGraphMenuGroup {
    title: string;
    blocks: FlowGraphBlock[];
}

const NODE_ACTION_BY_TYPE: ReadonlyMap<NodeType, EditorActionId> = new Map(
    EDITOR_ACTIONS.flatMap((action: EditorAction) =>
        action.nodeType && !action.param ? [[action.nodeType, action.id] as const] : []
    )
);

// A thin space: mac key symbols written side by side (⇧P) run together at the hint's small size.
const MAC_KEY_GAP = '\u2009';

@Component({
    selector: 'app-flow-graph-core-menu',
    imports: [MatTooltip, TooltipOnOverflowDirective],
    template: `
        @for (group of filteredGroups(); track group.title) {
            <section class="menu-group">
                <div class="menu-group__title">{{ group.title }}</div>
                <ul>
                    @for (block of group.blocks; track block.type) {
                        <li [class.note-row]="block.type === NodeType.NOTE">
                            <!-- aria-disabled, not disabled: a disabled End item would leave the Tab order. The name
                                 has a tooltip only while it is cut short. -->
                            <button
                                type="button"
                                class="menu-item"
                                [attr.data-test]="'add-node-' + block.type"
                                [attr.data-tour]="
                                    block.type === NodeType.PYTHON ? createFlowTourAnchors.pythonNodeMenuItem : null
                                "
                                [class.disabled]="isDisabled(block.type)"
                                [attr.aria-disabled]="isDisabled(block.type) || null"
                                appTooltipOnOverflow=".menu-group__item-label"
                                [matTooltip]="block.label"
                                matTooltipPosition="right"
                                (click)="onBlockClicked(block.type)"
                            >
                                <i
                                    class="node-icon"
                                    [class]="block.icon"
                                    [style.color]="block.color"
                                    aria-hidden="true"
                                ></i>
                                <span class="menu-group__item-label">{{ block.label }}</span>
                                @if (block.type === NodeType.NOTE) {
                                    <button
                                        type="button"
                                        class="area-draw-btn"
                                        aria-label="Place note with selected area"
                                        matTooltip="Place note with selected area"
                                        matTooltipPosition="right"
                                        (click)="$event.stopPropagation(); onAreaNoteClicked()"
                                    >
                                        <i
                                            class="ti ti-capture"
                                            aria-hidden="true"
                                        ></i>
                                    </button>
                                }
                                @if (block.keyHint; as keyHint) {
                                    <span
                                        class="key-hint"
                                        aria-hidden="true"
                                        >{{ keyHint }}</span
                                    >
                                } @else {
                                    <i
                                        class="ti ti-plus plus-icon"
                                        aria-hidden="true"
                                    ></i>
                                }
                            </button>
                        </li>
                    }
                </ul>
            </section>
        }
    `,
    styles: [
        `
            .menu-group__title {
                padding: 12px 16px 4px;
                color: var(--color-ks-transparent-text-60);
                font-size: var(--text-body-small-large-size);
                font-weight: var(--text-body-small-large-weight);
                line-height: var(--text-body-small-large-line-height);
                text-transform: uppercase;
                letter-spacing: 0.05em;
            }

            ul {
                list-style: none;
                padding: 0 16px;
                margin: 0;
            }

            .menu-item {
                display: flex;
                align-items: center;
                justify-content: space-between;
                flex: 1 1 auto;
                min-width: 0;
                padding: 12px 16px;
                border: none;
                border-radius: 8px;
                gap: 14px;
                background: none;
                color: inherit;
                font: inherit;
                text-align: left;
                cursor: pointer;
                transition: background 0.2s ease;
                position: relative;
                // The menu list scrolls and clips at its sides: the ring is drawn inside.
                outline-offset: -2px;
            }

            li {
                display: flex;
                align-items: center;
                border-radius: 8px;
            }

            li:hover {
                background: var(--graphite-780);
            }

            .menu-item:is(:hover, :focus-visible) {
                background: #2a2a2a;
            }

            .node-icon {
                display: inline-flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;
                font-size: 1.125rem;
            }

            .menu-group__item-label {
                flex: 1 1 auto;
                min-width: 0;
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }

            .plus-icon {
                margin-left: auto;
                color: var(--gray-475);
                opacity: 0;
                transition:
                    opacity 0.2s ease,
                    color 0.2s ease;
            }

            .menu-item:is(:hover, :focus-visible) .plus-icon {
                opacity: 1;
                color: inherit;
            }

            .key-hint {
                flex-shrink: 0;
                white-space: nowrap;
                color: var(--color-ks-transparent-text-60);
                font-size: var(--text-body-small-size);
                font-weight: var(--text-body-small-weight);
                line-height: var(--text-body-small-line-height);
                transition: color 0.2s ease;
            }

            .menu-item:is(:hover, :focus-visible) .key-hint {
                color: inherit;
            }

            .menu-item.disabled {
                opacity: 0.5;
                cursor: not-allowed;
                pointer-events: none;
            }

            /* Area-draw button shown only on the Note row */
            .area-draw-btn {
                display: flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;
                width: var(--control-height-sm);
                height: var(--control-height-sm);
                margin-right: 0.5rem;
                border-radius: var(--radius-sm);
                border: none;
                background: transparent;
                color: var(--color-ks-transparent-text-60);
                cursor: pointer;
                font-size: 1rem;
                transition:
                    background 0.2s ease,
                    color 0.2s ease;
                outline: none;
            }

            .area-draw-btn:hover {
                background: var(--graphite-600);
                color: var(--text);
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowGraphCoreMenuComponent {
    public readonly searchTerm = input('');
    public readonly nodeSelected = output<CreateNodeRequest>();

    readonly NodeType = NodeType;
    protected readonly createFlowTourAnchors = CREATE_FLOW_TOUR_ANCHORS;

    protected readonly filteredGroups = computed<FlowGraphMenuGroup[]>(() => {
        const term = this.searchTerm().toLowerCase();
        const keyHints = this.keyHints();
        return NODE_MENU_GROUPS.map((group) => ({
            title: group.title,
            blocks: group.types
                .filter((type) => !this.flowReadOnly.isNodeTypeReadOnly(type))
                .map((type) => toBlock(type, keyHints.get(type) ?? null))
                .filter((block) => block.label.toLowerCase().includes(term)),
        })).filter((group) => group.blocks.length > 0);
    });

    private readonly keyHints = computed(() => {
        const bindings = this.keymap.bindings();
        const keyHints = new Map<NodeType, string>();
        NODE_ACTION_BY_TYPE.forEach((actionId, type) => {
            const [chord] = bindings.get(actionId) ?? [];
            if (chord) {
                keyHints.set(type, formatChord(chord, this.keymap.isMac).join(this.keymap.isMac ? MAC_KEY_GAP : '+'));
            }
        });
        return keyHints;
    });

    private readonly keymap = inject(KeymapService);
    private readonly flowService = inject(FlowService);
    private readonly flowReadOnly = inject(FlowReadOnlyService);

    protected onBlockClicked(type: NodeType): void {
        if (this.isDisabled(type)) return;
        this.nodeSelected.emit({ type });
    }

    protected onAreaNoteClicked(): void {
        this.nodeSelected.emit({ type: NodeType.NOTE, areaSelection: true });
    }

    protected isDisabled(type: NodeType): boolean {
        if (type === NodeType.END) {
            return this.flowService.hasEndNode();
        }

        return false;
    }
}

function toBlock(type: MenuNodeType, keyHint: string | null): FlowGraphBlock {
    return {
        label: NODE_MENU_LABELS[type],
        type,
        icon: NODE_ICONS[type],
        color: NODE_COLORS[type],
        keyHint,
    };
}
