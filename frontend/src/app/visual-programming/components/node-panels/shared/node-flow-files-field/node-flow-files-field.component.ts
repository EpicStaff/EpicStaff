import { Component, computed, ElementRef, forwardRef, inject, input, signal, viewChild } from '@angular/core';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, HiddenItemLockComponent, MultiSelectComponent, SelectItem } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';

import { FLOW_FILE_ACTION_LABEL, FlowFileAction, FlowFilePermission } from '../../../../core/models/flow-files.model';
import { FlowService } from '../../../../services/flow.service';
import { FlowFileAccessStore } from '../../../../services/flow-file-access.store';
import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';

type NodeFlowFilePicks = (number | null)[];
type VisibleFlowFilePermission = FlowFilePermission & { storage_file: number };

/** The reader's actions a pick can need, in the order a refusal names the first one missing. */
const PICK_ACTIONS: readonly FlowFileAction[] = ['read', 'update', 'delete'];

/** The name of a hidden pick or row with no name; the action matrix names such a row the same way. */
const HIDDEN_FILE_NAME = 'Hidden file';

/** The list value of a hidden row, followed by its index among the hidden rows: it has no storage file id. */
const HIDDEN_ROW_VALUE_PREFIX = 'hidden-row-';

/**
 * A node's "Files" field: picks rows of its flow's Flow files (the unsaved flow's, rows added in this session
 * included). The value is the node's picks, the storage file of each picked row; a pick of a file the reader can't
 * see is `null`, shown by name with a lock and kept in every value the field gives.
 *
 * Picking is a grant: a row is offered when the reader holds every action the node gets from it, else it is greyed
 * with the reason. A pick the node already holds stays chosen and may be removed. A row whose file the reader can't see
 * is listed by its name with a lock and can't be picked or unpicked. A pick whose row is no longer in the flow is not
 * shown and is left out of the next value the field gives.
 */
@Component({
    selector: 'app-node-flow-files-field',
    imports: [
        AppSvgIconComponent,
        HiddenItemLockComponent,
        MatTooltip,
        MultiSelectComponent,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './node-flow-files-field.component.html',
    styleUrls: ['./node-flow-files-field.component.scss'],
    providers: [
        { provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => NodeFlowFilesFieldComponent), multi: true },
    ],
})
export class NodeFlowFilesFieldComponent implements ControlValueAccessor {
    /** The node only reads files (File Extractor, Audio): it gets View of a picked row, so a pick needs View only. */
    public readonly viewOnly = input<boolean>(false);
    /** The names of the node's picked files by id, from its `storageFilePickNames` of this field: name hidden picks. */
    public readonly pickNames = input<Readonly<Record<string, string>> | undefined>(undefined);

    private readonly trigger = viewChild<ElementRef<HTMLButtonElement>>('trigger');
    protected readonly multiSelect = viewChild.required(MultiSelectComponent);

    protected readonly picks = signal<NodeFlowFilePicks>([]);
    protected readonly isDisabled = signal(false);
    /** The dropdown is as wide as the trigger, measured on the last open. */
    private readonly measuredWidth = signal<string | null>(null);
    protected readonly panelWidth = computed(() => this.measuredWidth() ?? '390px');

    private readonly flowService = inject(FlowService);
    private readonly fileAccess = inject(FlowFileAccessStore);
    private readonly flowFilesDialog = inject(FlowFilesDialogService);

    private readonly rows = computed(() => this.flowService.storageFilePermissions());
    private readonly visibleRows = computed(() =>
        this.rows().filter((row): row is VisibleFlowFilePermission => row.storage_file !== null)
    );
    private readonly hiddenRows = computed(() => this.rows().filter((row) => row.storage_file === null));
    protected readonly hasNoRows = computed(() => this.rows().length === 0);

    /** The picks of a visible row of the unsaved flow: the ones the list shows ticked. */
    protected readonly shownPickIds = computed(() => {
        const rowIds = new Set(this.visibleRows().map((row) => row.storage_file));
        return this.picks().filter((pick): pick is number => pick !== null && rowIds.has(pick));
    });

    /**
     * The names of the node's hidden picks that it has a name for. A hidden pick's file is a hidden row of the flow
     * (its row is hidden from the reader too), so it is told by that row's name; both are listed in id order.
     */
    private readonly knownHiddenPickNames = computed(() => {
        const hiddenRowNames = new Set(this.hiddenRows().map(hiddenRowName));
        const hiddenPickCount = this.picks().filter((pick) => pick === null).length;
        return Object.values(this.pickNames() ?? {})
            .filter((name) => hiddenRowNames.has(name))
            .slice(0, hiddenPickCount);
    });

    /** One name per hidden pick, listed under the trigger. */
    protected readonly hiddenPickNames = computed(() =>
        this.picks()
            .filter((pick) => pick === null)
            .map((_, index) => this.knownHiddenPickNames()[index] ?? HIDDEN_FILE_NAME)
    );

    /**
     * The hidden rows as list items: by name with the hidden-item lock, never changed, ticked when they are the node's
     * hidden picks. Their values are no storage file ids, so they never reach the field's value.
     */
    private readonly hiddenRowItems = computed(() => {
        const pickedNames = new Set(this.knownHiddenPickNames());
        return this.hiddenRows().map((row, index) => {
            const name = hiddenRowName(row);
            const item: SelectItem<string> = {
                name,
                value: `${HIDDEN_ROW_VALUE_PREFIX}${index}`,
                disabled: true,
                hiddenKind: 'file',
            };
            return { item, isPicked: pickedNames.has(name) };
        });
    });

    /** Every row of the flow, the visible ones first; only the picked ones while the field is read-only. */
    protected readonly items = computed<SelectItem[]>(() => {
        const picked = new Set(this.shownPickIds());
        const visibleRows = this.isDisabled()
            ? this.visibleRows().filter((row) => picked.has(row.storage_file))
            : this.visibleRows();
        const visibleItems = visibleRows.map((row): SelectItem<number> => {
            const name = rowName(row);
            const refusal = picked.has(row.storage_file) ? null : this.pickRefusal(row, name);
            return refusal
                ? { name, value: row.storage_file, disabled: true, disabledReason: refusal }
                : { name, value: row.storage_file };
        });
        const hiddenItems = this.hiddenRowItems()
            .filter(({ isPicked }) => isPicked || !this.isDisabled())
            .map(({ item }) => item);
        return [...visibleItems, ...hiddenItems];
    });

    /** The values the list shows ticked: the shown picks and the hidden rows the node picks. */
    protected readonly tickedValues = computed<unknown[]>(() => [
        ...this.shownPickIds(),
        ...this.hiddenRowItems()
            .filter(({ isPicked }) => isPicked)
            .map(({ item }) => item.value),
    ]);

    protected readonly pickedNames = computed(() => {
        const nameById = new Map(this.visibleRows().map((row) => [row.storage_file, rowName(row)]));
        return this.shownPickIds()
            .map((id) => nameById.get(id))
            .join(', ');
    });

    private onChange: (value: NodeFlowFilePicks) => void = () => {};
    private onTouched: () => void = () => {};

    public writeValue(value: NodeFlowFilePicks | null | undefined): void {
        this.picks.set(value ?? []);
    }

    public registerOnChange(onChange: (value: NodeFlowFilePicks) => void): void {
        this.onChange = onChange;
    }

    public registerOnTouched(onTouched: () => void): void {
        this.onTouched = onTouched;
    }

    public setDisabledState(isDisabled: boolean): void {
        this.isDisabled.set(isDisabled);
    }

    protected openPicker(): void {
        const element = this.trigger()?.nativeElement;
        if (!element) return;
        const width = element.getBoundingClientRect().width;
        if (width > 0) this.measuredWidth.set(`${width}px`);
        this.multiSelect().openAt(element, this.tickedValues());
    }

    protected openFlowFiles(): void {
        this.flowFilesDialog.open();
    }

    /**
     * The picks after the list saved `selected`: hidden picks kept where they are, the others in their order, the new
     * ones after them. A pick whose row is no longer in the flow is left out.
     */
    protected onSelectionChange(selected: unknown[]): void {
        const chosen = new Set(selected.filter((value): value is number => typeof value === 'number'));
        const shown = new Set(this.shownPickIds());
        const kept = this.picks().filter((pick) => pick === null || (shown.has(pick) && chosen.has(pick)));
        const added = [...chosen].filter((id) => !shown.has(id));
        const picks = [...kept, ...added];
        this.picks.set(picks);
        this.onChange(picks);
        this.onTouched();
    }

    /**
     * Why the reader may not pick `row`, or null when they may: they must hold every action the node gets from it (a
     * code node: every action of the row, List judged as View; a View-only node: View). Without the summary of the
     * reader's actions nothing is known, so nothing may be picked. A row the summary lacks was added in this session:
     * the Flow files dialog let the reader tick only what they hold.
     */
    private pickRefusal(row: VisibleFlowFilePermission, path: string): string | null {
        const held = this.fileAccess.isLoaded() ? this.fileAccess.heldActions(row.storage_file) : [];
        if (held === null) return null;
        const needed: readonly FlowFileAction[] = this.viewOnly()
            ? ['read']
            : row.actions.map((action) => (action === 'list' ? 'read' : action));
        const missing = PICK_ACTIONS.find((action) => needed.includes(action) && !held.includes(action));
        if (!missing) return null;
        const action = FLOW_FILE_ACTION_LABEL[missing];
        return path.endsWith('/')
            ? `Your role lacks ${action} on "${path}" or on something inside it.`
            : `Your role lacks ${action} on "${path}".`;
    }
}

/** A hidden row's name, given also for a file the reader can't see. */
function hiddenRowName(row: FlowFilePermission): string {
    return row.reference_names?.storage_file ?? HIDDEN_FILE_NAME;
}

/** A row's path: a folder's ends with `/`. */
function rowName(row: VisibleFlowFilePermission): string {
    return row.reference_names?.storage_file ?? String(row.storage_file);
}
