import { CdkDragDrop } from '@angular/cdk/drag-drop';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    inject,
    Injector,
    input,
    OnInit,
    output,
    signal,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';

import { CreateCustomToolTourActions } from '../../../../../../features/create-tool-tour/create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../../features/create-tool-tour/create-tool-tour-anchors';
import { TableRow } from '../../../../../../shared/components/dynamic-table/dynamic-table.models';
import { SelectItem } from '../../../../../../shared/components/select/select.component';
import {
    rowDataToVariable,
    ToolVariable,
    validateVariablesTree,
    VARIABLE_SECTIONS,
    VariableInputType,
    variableToRowData,
} from '../../parameters';
import { VariableSectionComponent, VariableSectionMode } from '../variable-section/variable-section.component';
import { BreadcrumbItem, VariablesBreadcrumbComponent } from '../variables-breadcrumb/variables-breadcrumb.component';

export type DrillStepKind = 'object' | 'array';

export interface DrillStep {
    sectionType: VariableInputType;

    rowIndex: number;
    label: string;
    kind: DrillStepKind;
}

const ITEM_ROW_NAME = 'item';

@Component({
    selector: 'app-parameters-table-view',
    imports: [VariablesBreadcrumbComponent, VariableSectionComponent],
    templateUrl: './parameters-table-view.component.html',
    styleUrls: ['./parameters-table-view.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ParametersTableViewComponent implements OnInit {
    variables = input.required<ToolVariable[]>();
    initialDrillStack = input<DrillStep[]>([]);
    readOnly = input<boolean>(false);
    variablesChange = output<ToolVariable[]>();
    drillStackChange = output<DrillStep[]>();

    readonly VARIABLE_SECTIONS = VARIABLE_SECTIONS;

    readonly parameterRowDropConnectedIds = ['ptv-user', 'ptv-agent', 'ptv-mixed'] as const;

    readonly parameterRowSyncRevision = signal(0);

    private readonly sectionRefs = viewChildren(VariableSectionComponent);
    private readonly breadcrumb = viewChild.required(VariablesBreadcrumbComponent);
    private readonly injector = inject(Injector);
    private readonly destroyRef = inject(DestroyRef);
    private readonly tourActions = inject(CreateCustomToolTourActions);

    private readonly userVariables = signal<ToolVariable[]>([]);
    private readonly agentVariables = signal<ToolVariable[]>([]);
    private readonly mixedVariables = signal<ToolVariable[]>([]);

    private readonly drillStack = signal<DrillStep[]>([]);

    public readonly crumbs = computed<BreadcrumbItem[]>(() => {
        const stack = this.drillStack();
        return [
            { icon: 'home', label: '' },
            ...stack.map((step) => ({
                icon: step.kind === 'array' ? 'square-brackets' : 'brackets',
                label: step.label,
            })),
        ];
    });

    public readonly isDrilling = computed(() => this.drillStack().length > 0);

    public readonly currentSectionType = computed<VariableInputType | null>(() => {
        const stack = this.drillStack();
        return stack.length > 0 ? stack[0].sectionType : null;
    });

    public readonly currentDrillSectionConfig = computed(() => {
        const sectionType = this.currentSectionType();
        return sectionType ? this.getSectionConfig(sectionType) : null;
    });

    public readonly currentDrillMode = computed<VariableSectionMode>(() => {
        const stack = this.drillStack();
        const last = stack[stack.length - 1];
        return last?.kind === 'array' ? 'array-values' : 'rows';
    });

    public readonly currentDrillRows = computed<Record<string, unknown>[]>(() =>
        this.getVariablesAtCurrentDrill().map(variableToRowData)
    );

    /**
     * `data-tour` anchor on the drilled section's add-row button, exposed to the Create Tool tour. Set only on the
     * first drill level into the top-level user-input row — the tour's add-child-user-input step targets it. Null
     * otherwise, so nested drills and other sections keep their default anchor.
     */
    public readonly drillAddButtonTourAnchor = computed<string | null>(() => {
        const stack = this.drillStack();
        if (stack.length !== 1) return null;
        if (stack[0].sectionType !== 'user_input') return null;
        if (stack[0].rowIndex !== 0) return null;
        return CREATE_TOOL_TOUR_ANCHORS.childUserInputAddButton;
    });

    /** `data-tour` anchor on the whole breadcrumb nav, set only while drilled one level into the first user-input row. */
    public readonly breadcrumbNavTourAnchor = computed<string | null>(() => {
        const stack = this.drillStack();
        if (stack.length !== 1) return null;
        if (stack[0].sectionType !== 'user_input') return null;
        if (stack[0].rowIndex !== 0) return null;
        return CREATE_TOOL_TOUR_ANCHORS.breadcrumbNav;
    });

    /**
     * `data-tour` anchors for the first child row's cells in the drilled-in nested table. Forwarded via
     * `getCellTourAnchor` to `app-dynamic-table`. Returns null for every other row / column / section / drill level.
     */
    readonly firstChildUserInputRowTourAnchor = (row: TableRow, colKey: string, rowIndex: number): string | null => {
        if (rowIndex !== 0) return null;
        const stack = this.drillStack();
        if (stack.length !== 1) return null;
        if (stack[0].sectionType !== 'user_input') return null;
        if (stack[0].rowIndex !== 0) return null;
        switch (colKey) {
            case 'name':
                return CREATE_TOOL_TOUR_ANCHORS.childUserInputRowName;
            case 'default_value':
                // Only anchored for primitive types — object/array rows render this cell as the "Define fields" nav
                // button, and the tour doesn't walk into a second drill level.
                return this.isNavigateCellForFields(row)
                    ? null
                    : CREATE_TOOL_TOUR_ANCHORS.childUserInputRowDefaultValue;
            default:
                return null;
        }
    };

    public readonly externalDuplicatesByType = computed<Record<VariableInputType, Map<string, Set<string>>>>(() => {
        const userNames = this.collectNames(this.userVariables());
        const agentNames = this.collectNames(this.agentVariables());
        const mixedNames = this.collectNames(this.mixedVariables());

        return {
            user_input: new Map([['name', this.unionSets(agentNames, mixedNames)]]),
            agent_input: new Map([['name', this.unionSets(userNames, mixedNames)]]),
            mixed: new Map([['name', this.unionSets(userNames, agentNames)]]),
        };
    });

    validate(): void {
        for (const section of this.sectionRefs()) {
            section.validate();
        }
    }

    isValid(): boolean {
        if (!this.sectionRefs().every((section) => section.isValid())) {
            return false;
        }

        const user = this.userVariables();
        const agent = this.agentVariables();
        const mixed = this.mixedVariables();
        if (!validateVariablesTree(user) || !validateVariablesTree(agent) || !validateVariablesTree(mixed)) {
            return false;
        }

        const topNames = [...user, ...agent, ...mixed].map((v) => v.name?.trim()).filter(Boolean) as string[];
        if (new Set(topNames).size !== topNames.length) {
            return false;
        }

        return true;
    }

    ngOnInit(): void {
        const source = this.variables();
        this.userVariables.set(source.filter((v) => v.input_type === 'user_input'));
        this.agentVariables.set(source.filter((v) => v.input_type === 'agent_input'));
        this.mixedVariables.set(source.filter((v) => v.input_type === 'mixed'));
        this.drillStack.set(this.coerceDrillStack(this.initialDrillStack()));
    }

    constructor() {
        effect(() => {
            const stack = this.drillStack();
            untracked(() => this.drillStackChange.emit(stack));
        });

        // Register the view-local handlers the Create Tool tour calls from its Back handlers:
        //   - backToTopLevel un-drills, used as Back from the drilled steps,
        //   - closeOpenTypeDropdown closes an open Type picker, used as Back from the row-type-pick-object step.
        // No-op when the tour is inactive — the facade reads these only on demand.
        const teardown = this.tourActions.register({
            backToTopLevel: () => this.drillStack.set([]),
            closeOpenTypeDropdown: () => this.closeOpenTypeDropdownInDom(),
        });
        this.destroyRef.onDestroy(teardown);
    }

    /**
     * `data-tour` anchors for the first user-input row's cells, so the Create Tool tour can spotlight them one by one.
     * Returns null for every other row and every other section (and for all cells while drilled in). Bound on the
     * top-level user-input `app-variable-section` only via `getCellTourAnchor`; drilled-in / nested tables don't set
     * anchors.
     */
    readonly firstUserInputRowTourAnchor = (row: TableRow, colKey: string, rowIndex: number): string | null => {
        if (rowIndex !== 0) return null;
        switch (colKey) {
            case 'name':
                return CREATE_TOOL_TOUR_ANCHORS.userInputRowName;
            case 'type':
                return CREATE_TOOL_TOUR_ANCHORS.userInputRowType;
            case 'default_value':
                // Only anchored when the cell is actually the "Define fields" navigate cell (row is object/array).
                return this.isNavigateCellForFields(row) ? CREATE_TOOL_TOUR_ANCHORS.userInputRowFields : null;
            case 'description':
                return CREATE_TOOL_TOUR_ANCHORS.userInputRowDesc;
            case 'required':
                return CREATE_TOOL_TOUR_ANCHORS.userInputRowRequired;
            default:
                return null;
        }
    };

    /**
     * `data-tour` anchor for the Type cell's dropdown panel on the first user-input row only. Lets the tour advance
     * when the user opens the picker (the panel sits in a CDK overlay outside the row), and spotlight it as a whole.
     */
    readonly firstUserInputRowDropdownTourAnchor = (
        _row: TableRow,
        colKey: string,
        rowIndex: number
    ): string | null => {
        if (rowIndex !== 0) return null;
        return colKey === 'type' ? CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeDropdown : null;
    };

    /**
     * `data-tour` anchor for the single 'object' option inside the Type cell's dropdown on the first user-input row.
     * Every other option, every other cell and every other row returns null, so the tour's shield covers the rest of
     * the panel and only object stays clickable.
     */
    readonly firstUserInputRowOptionTourAnchor = (
        _row: TableRow,
        colKey: string,
        item: SelectItem,
        rowIndex: number
    ): string | null => {
        if (rowIndex !== 0 || colKey !== 'type') return null;
        return item.value === 'object' ? CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeObject : null;
    };

    private isNavigateCellForFields(row: TableRow): boolean {
        const t = row.data['type'];
        return t === 'object' || t === 'array';
    }

    getSectionInitialRows(type: VariableInputType): Record<string, unknown>[] {
        return this.getSectionVariables(type).map(variableToRowData);
    }

    onSectionRowsChange(type: VariableInputType, rows: Record<string, unknown>[]): void {
        this.setSectionVariables(
            type,
            rows.map((data) => rowDataToVariable(data, type))
        );
        this.emitAll();
    }

    parameterRowDropListId(type: VariableInputType): string | null {
        return this.readOnly() || this.isDrilling() ? null : this.parameterDropIdForType(type);
    }

    parameterRowDropConnectedTo(): string[] {
        return this.readOnly() || this.isDrilling() ? [] : [...this.parameterRowDropConnectedIds];
    }

    onCrossListDrop(event: CdkDragDrop<unknown[]>): void {
        const sourceType = this.dropListElementIdToInputType(event.previousContainer.id);
        const targetType = this.dropListElementIdToInputType(event.container.id);
        if (!sourceType || !targetType || sourceType === targetType) {
            return;
        }

        const previousIndex = event.previousIndex;
        const currentIndex = event.currentIndex;

        const sourceVars = [...this.getSectionVariables(sourceType)];
        const targetVars = [...this.getSectionVariables(targetType)];

        if (previousIndex < 0 || previousIndex >= sourceVars.length) {
            return;
        }
        if (currentIndex < 0 || currentIndex > targetVars.length) {
            return;
        }

        const [moved] = sourceVars.splice(previousIndex, 1);
        const transformed = this.applyVariableTargetSection(moved, targetType);
        targetVars.splice(currentIndex, 0, transformed);

        this.setSectionVariables(sourceType, sourceVars);
        this.setSectionVariables(targetType, targetVars);
        this.parameterRowSyncRevision.update((n) => n + 1);
        this.emitAll();
    }

    onNavigate(event: { row: TableRow; rowIndex: number; sectionType: VariableInputType }): void {
        const rowType = event.row.data['type'];
        const kind: DrillStepKind = rowType === 'array' ? 'array' : 'object';
        const baseLabel = String(event.row.data['name'] ?? '');
        const label = baseLabel || (kind === 'array' ? ITEM_ROW_NAME : 'Object');
        const wasDrilling = this.isDrilling();
        this.drillStack.update((stack) => [
            ...stack,
            {
                sectionType: stack.length > 0 ? stack[0].sectionType : event.sectionType,
                rowIndex: event.rowIndex,
                label,
                kind,
            },
        ]);
        if (wasDrilling) {
            this.parameterRowSyncRevision.update((n) => n + 1);
        }
        // The row's navigate button goes with the table it was in: the focus moves to the crumb of the new level.
        afterNextRender(() => this.breadcrumb().focusCurrent(), { injector: this.injector });
    }

    onCrumbClick(index: number): void {
        if (index === 0) {
            this.drillStack.set([]);
            return;
        }

        this.drillStack.update((stack) => stack.slice(0, index));
        this.parameterRowSyncRevision.update((n) => n + 1);
    }

    onDrillRowsChange(rows: Record<string, unknown>[]): void {
        const sectionType = this.currentSectionType();
        if (!sectionType) {
            return;
        }

        const stack = this.drillStack();

        const children = rows.map((data) => rowDataToVariable(data, sectionType));

        const roots = this.getSectionVariables(sectionType);
        const updatedRoots = setStackOnRoots(roots, stack, children);
        this.setSectionVariables(sectionType, updatedRoots);

        this.emitAll();
    }

    private getSectionVariables(type: VariableInputType): ToolVariable[] {
        switch (type) {
            case 'user_input':
                return this.userVariables();
            case 'agent_input':
                return this.agentVariables();
            case 'mixed':
                return this.mixedVariables();
        }
    }

    private setSectionVariables(type: VariableInputType, vars: ToolVariable[]): void {
        switch (type) {
            case 'user_input':
                this.userVariables.set(vars);
                break;
            case 'agent_input':
                this.agentVariables.set(vars);
                break;
            case 'mixed':
                this.mixedVariables.set(vars);
                break;
        }
    }

    private getSectionConfig(type: VariableInputType) {
        return VARIABLE_SECTIONS.find((section) => section.inputType === type) ?? null;
    }

    private coerceDrillStack(stack: DrillStep[]): DrillStep[] {
        if (!stack || stack.length === 0) {
            return [];
        }

        const sectionType = stack[0].sectionType;
        let cursor: ToolVariable[] = this.getSectionVariables(sectionType);
        const valid: DrillStep[] = [];

        for (const step of stack) {
            if (step.sectionType !== sectionType) break;

            const target = cursor[step.rowIndex];
            if (!target) break;
            if (target.type !== step.kind) break;

            valid.push({
                sectionType,
                rowIndex: step.rowIndex,
                label: String(target.name ?? (step.kind === 'array' ? ITEM_ROW_NAME : 'Object')),
                kind: step.kind,
            });
            cursor = Array.isArray(target.children) ? target.children : [];
        }

        return valid;
    }

    private getVariablesAtCurrentDrill(): ToolVariable[] {
        const stack = this.drillStack();
        if (stack.length === 0) return [];

        const sectionType = stack[0].sectionType;
        let cursor: ToolVariable[] = this.getSectionVariables(sectionType);

        for (let i = 0; i < stack.length; i++) {
            const target = cursor[stack[i].rowIndex];
            if (!target) return [];
            const children = Array.isArray(target.children) ? target.children : [];
            if (i === stack.length - 1) return children;
            cursor = children;
        }

        return [];
    }

    private emitAll(): void {
        this.variablesChange.emit([...this.userVariables(), ...this.agentVariables(), ...this.mixedVariables()]);
    }

    private parameterDropIdForType(type: VariableInputType): string {
        switch (type) {
            case 'user_input':
                return 'ptv-user';
            case 'agent_input':
                return 'ptv-agent';
            case 'mixed':
                return 'ptv-mixed';
        }
    }

    private dropListElementIdToInputType(id: string): VariableInputType | null {
        switch (id) {
            case 'ptv-user':
                return 'user_input';
            case 'ptv-agent':
                return 'agent_input';
            case 'ptv-mixed':
                return 'mixed';
            default:
                return null;
        }
    }

    private applyVariableTargetSection(variable: ToolVariable, target: VariableInputType): ToolVariable {
        return {
            ...variable,
            input_type: target,
            required: target === 'agent_input',
        };
    }

    private collectNames(vars: ToolVariable[]): Set<string> {
        const names = new Set<string>();
        for (const v of vars) {
            const name = v.name?.trim();
            if (name) names.add(name);
        }
        return names;
    }

    private unionSets(a: Set<string>, b: Set<string>): Set<string> {
        const result = new Set<string>(a);
        for (const v of b) result.add(v);
        return result;
    }

    /**
     * Closes an open Type dropdown on a user-input row by clicking the CDK overlay's transparent backdrop (the backdrop
     * the select installs to catch outside-clicks). The dropdown anchor sits inside a CDK overlay pane outside this
     * component's view, so we reach it via the document. No-op when no dropdown is open.
     */
    private closeOpenTypeDropdownInDom(): void {
        const panel = document.querySelector<HTMLElement>(
            `[data-tour="${CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeDropdown}"]`
        );
        if (!panel) return;
        const backdrop = document.querySelector<HTMLElement>(
            '.cdk-overlay-backdrop.cdk-overlay-transparent-backdrop, .cdk-overlay-backdrop.transparent-backdrop'
        );
        backdrop?.click();
    }
}

function setStackOnRoots(roots: ToolVariable[], stack: DrillStep[], children: ToolVariable[]): ToolVariable[] {
    if (stack.length === 0) return roots;
    const [first, ...rest] = stack;
    return roots.map((variable, i) => (i === first.rowIndex ? setChildrenAtPath(variable, rest, children) : variable));
}

function setChildrenAtPath(variable: ToolVariable, rest: DrillStep[], children: ToolVariable[]): ToolVariable {
    if (rest.length === 0) {
        return { ...variable, children };
    }
    const cur = Array.isArray(variable.children) ? variable.children : [];
    const [next, ...rest2] = rest;
    return {
        ...variable,
        children: cur.map((c, i) => (i === next.rowIndex ? setChildrenAtPath(c, rest2, children) : c)),
    };
}
