import { Component, computed, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormArray, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CheckboxComponent,
    CustomInputComponent,
    HintMessageComponent,
    NumberStepperComponent,
    SelectComponent,
    SelectItem,
    StringListComponent,
    TextareaComponent,
    TooltipComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { NodeType } from '@shared/models';
import { Subscription } from 'rxjs';

import { FlowsApiService } from '../../../../features/flows/services/flows-api.service';
import { generatePortsForNode } from '../../../core/helpers/helpers';
import {
    formatWaitSeconds,
    HUMAN_APPROVAL_WAIT_MAX_SECONDS,
    HumanApprovalWaitUnit,
    largestWaitUnit,
    WAIT_UNIT_SECONDS,
} from '../../../core/helpers/human-approval-wait.util';
import { getHumanApprovalNodeHeight } from '../../../core/helpers/node-size.util';
import {
    ApproverCandidate,
    HUMAN_APPROVAL_FORM_LABELS,
    HumanApprovalNodeData,
    HumanApprovalResponseType,
    ListedApprover,
} from '../../../core/models/human-approval-node.model';
import { HumanApprovalNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { fieldChangeFor, mapFieldRowChanges, showsFieldMarks } from '../../../utils/diff';
import { DiffFieldMarkChange, DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { InputMapComponent } from '../../input-map/input-map.component';
import { inputMapFromRows } from '../../input-map/input-map-rows';

/** The backend's limit for the message. */
const MESSAGE_MAX_LENGTH = 5000;
/** How long typing must pause before the members are searched. */
const SEARCH_DEBOUNCE_MS = 300;
/** The backend's limits for the Choices options. */
const CHOICES_MIN = 2;
const CHOICES_MAX = 20;
const CHOICE_MAX_LENGTH = 200;

/** What the Timeout select offers: no limit, or a wait counted in one unit. */
type TimeoutUnit = 'forever' | HumanApprovalWaitUnit;

/** The options as saved: trimmed, in the author's order, empty rows left out. */
function filledChoices(rows: readonly (string | null)[]): string[] {
    return rows.map((row) => (row ?? '').trim()).filter((row) => row !== '');
}

/** Close to the backend's `casefold()`, which tells options apart. */
function choiceKey(option: string): string {
    return option.trim().toUpperCase().toLowerCase();
}

/** The most of a unit the 30-day limit holds: 30 days, 720 hours, 43 200 minutes. */
function maxWaitAmount(unit: HumanApprovalWaitUnit): number {
    return HUMAN_APPROVAL_WAIT_MAX_SECONDS / WAIT_UNIT_SECONDS[unit];
}

function clampWaitAmount(amount: number, unit: HumanApprovalWaitUnit): number {
    return Math.min(Math.max(Math.round(amount), 1), maxWaitAmount(unit));
}

/** The Timeout as the read-only panel and the diff tooltip say it: `Forever`, `3 days`. */
function timeoutText(enabled: unknown, seconds: unknown): string {
    if (enabled !== true) return 'Forever';
    return typeof seconds === 'number' ? formatWaitSeconds(seconds) : 'Not set';
}

let nextPanelId = 0;

@Component({
    selector: 'app-human-approval-node-panel',
    imports: [
        ReactiveFormsModule,
        SelectComponent,
        NumberStepperComponent,
        ButtonComponent,
        MatTooltipModule,
        AppSvgIconComponent,
        CustomInputComponent,
        HintMessageComponent,
        TextareaComponent,
        TooltipComponent,
        ValidationErrorsComponent,
        StringListComponent,
        CheckboxComponent,
        InputMapComponent,
        DiffFieldMarkComponent,
    ],
    templateUrl: './human-approval-node-panel.component.html',
    styleUrls: ['./human-approval-node-panel.component.scss'],
})
export class HumanApprovalNodePanelComponent extends BaseSidePanel<HumanApprovalNodeModel> {
    public readonly graphId = input<number | null>(null);

    private readonly approverSelect = viewChild<SelectComponent>('approverSelect');

    /** The members the last search returned. */
    protected readonly candidates = signal<ApproverCandidate[]>([]);
    protected readonly candidatesFailed = signal(false);
    /** Ids of the listed members, in the order they were picked. */
    protected readonly pickedIds = signal<number[]>([]);
    /**
     * The names of the listed members: from the node (the graph GET sends them to any reader) plus every member
     * picked while the panel is open. A version snapshot lists its members by email only, without ids.
     */
    private readonly listedApprovers = signal<ListedApprover[]>([]);
    protected readonly pickedMembers = computed<ListedApprover[]>(() => {
        const listed = this.listedApprovers();
        const byId = new Map(listed.map((approver) => [approver.id, approver]));
        // A listed member the GET leaves out is no longer active in the organization.
        const members = this.pickedIds().map((id) => byId.get(id) ?? { id, name: `Member ${id}`, email: '' });
        return [...members, ...listed.filter((approver) => approver.id === null)];
    });
    /** The members the search returned that are not listed yet. */
    protected readonly approverItems = computed<SelectItem<number>[]>(() => {
        const picked = new Set(this.pickedIds());
        return this.candidates()
            .filter((candidate) => !picked.has(candidate.id))
            .map((candidate) => ({
                value: candidate.id,
                name: candidate.name,
                subtitle: candidate.email !== candidate.name ? candidate.email : undefined,
            }));
    });
    protected readonly approversNotFoundText = computed(() =>
        this.candidatesFailed() ? 'Could not load the members.' : 'No members to add.'
    );
    /** Only a user who may both edit and run the flow changes the approvers: they decide how the flow runs. */
    protected readonly approversLocked = computed(() => this.isReadOnly() || !this.flowReadOnly.canChangeApprovers());
    /** Editable flow, but no Flows:Use: the picker says why it is locked. */
    protected readonly approversNeedRunPermission = computed(
        () => !this.isReadOnly() && !this.flowReadOnly.canChangeApprovers()
    );
    /** Changes tab of a version preview: what a restore does to each Input List row; `null` anywhere else. */
    protected readonly inputMapRowChanges = computed(() => mapFieldRowChanges(this.panelDiff(), 'input_map'));
    /**
     * Changes tab of a version preview: what a restore does to the Timeout, as one text for both of its fields. The
     * panel shows the version, so a field the restore leaves alone is the same on both sides.
     */
    protected readonly timeoutChange = computed<DiffFieldMarkChange | null>(() => {
        const diff = this.panelDiff();
        if (!showsFieldMarks(diff)) return null;
        const enabled = fieldChangeFor(diff, 'timeout_enabled');
        const seconds = fieldChangeFor(diff, 'timeout_seconds');
        if (enabled === null && seconds === null) return null;
        const data = this.node().data;
        return {
            current: timeoutText(
                enabled ? enabled.current : data.timeout_enabled,
                seconds ? seconds.current : data.timeout_seconds
            ),
            version: timeoutText(data.timeout_enabled, data.timeout_seconds),
        };
    });
    /** The Timeout as text, for the read-only panel. */
    protected readonly timeoutReadonlyText = computed(() =>
        timeoutText(this.node().data.timeout_enabled, this.node().data.timeout_seconds)
    );

    protected readonly messageMaxLength = MESSAGE_MAX_LENGTH;
    protected readonly choicesMax = CHOICES_MAX;
    protected readonly choicesMaxText = `A node can have at most ${CHOICES_MAX} options.`;
    protected readonly formItems: SelectItem<HumanApprovalResponseType>[] = (
        Object.keys(HUMAN_APPROVAL_FORM_LABELS) as HumanApprovalResponseType[]
    ).map((value) => ({ value, name: HUMAN_APPROVAL_FORM_LABELS[value] }));
    protected readonly timeoutUnitItems: SelectItem<TimeoutUnit>[] = [
        { value: 'forever', name: 'Forever' },
        { value: 'days', name: 'Days', tip: 'Recommended' },
        { value: 'hours', name: 'Hours' },
        { value: 'minutes', name: 'Minutes' },
    ];
    private readonly panelId = nextPanelId++;
    protected readonly approversLabelId = `human-approval-approvers-label-${this.panelId}`;
    protected readonly timeoutLabelId = `human-approval-timeout-label-${this.panelId}`;
    /** The per-option checks, shown under the option's row; they never block the panel save, the flow save refuses them. */
    protected readonly choiceNote = (option: string, optionsAbove: readonly string[]): string | null => {
        if (option.length > CHOICE_MAX_LENGTH) return `Each option needs 1 to ${CHOICE_MAX_LENGTH} characters.`;
        const key = choiceKey(option);
        return optionsAbove.some((above) => choiceKey(above) === key) ? 'Options must be different.' : null;
    };

    private readonly panelDiff = inject(NODE_PANEL_DIFF);
    private readonly flowsApi = inject(FlowsApiService);
    private searchQuery = '';
    private searchTimer: ReturnType<typeof setTimeout> | null = null;
    private candidatesRequest: Subscription | null = null;

    constructor() {
        super();
        // The first members show as soon as the flow is known, before anything is typed. Locked approvers list no
        // candidates: nothing can be picked, and the list needs Flows:Update and Flows:Use (a 403 would make the
        // forbidden interceptor reload the page).
        effect(() => {
            this.graphId();
            if (this.approversLocked()) return;
            untracked(() => this.loadCandidates());
        });
        this.destroyRef.onDestroy(() => this.cancelSearchTimer());
    }

    public get activeColor(): string {
        return 'var(--accent-color)';
    }

    public get inputMapPairs(): FormArray {
        return this.form.get('input_map') as FormArray;
    }

    protected get isChoicesForm(): boolean {
        return this.form.get('response_type')?.value === 'choices';
    }

    /** Fewer options than the backend takes; the string list itself says when there are too many. */
    protected get choicesHint(): string | null {
        if (this.isReadOnly()) return null;
        const options = filledChoices(this.form.get('choices')?.value ?? []);
        return options.length < CHOICES_MIN ? `Add at least ${CHOICES_MIN} options.` : null;
    }

    protected get timeoutUnit(): TimeoutUnit {
        return this.form.get('timeout_unit')?.value ?? 'forever';
    }

    /** The wait in the selected unit; `null` while none is set. */
    protected get timeoutAmount(): number | null {
        const unit = this.timeoutUnit;
        const seconds = this.form.get('timeout_seconds')?.value as number | null;
        return unit === 'forever' || seconds === null ? null : seconds / WAIT_UNIT_SECONDS[unit];
    }

    protected get timeoutMaxAmount(): number | null {
        const unit = this.timeoutUnit;
        return unit === 'forever' ? null : maxWaitAmount(unit);
    }

    /** The stepper sends `null` while its field is retyped; it falls back to its minimum on blur. */
    protected setTimeoutAmount(amount: number | null): void {
        const unit = this.timeoutUnit;
        if (amount === null || unit === 'forever') return;
        this.form.get('timeout_seconds')?.setValue(clampWaitAmount(amount, unit) * WAIT_UNIT_SECONDS[unit]);
    }

    /** The search text as typed; the members are searched once typing pauses. */
    protected onApproverSearch(text: string): void {
        const query = text.trim();
        if (query === this.searchQuery) return;
        this.searchQuery = query;
        this.cancelSearchTimer();
        this.searchTimer = setTimeout(() => {
            this.searchTimer = null;
            this.loadCandidates();
        }, SEARCH_DEBOUNCE_MS);
    }

    /** The select only adds to the list: it shows its placeholder again after every pick. */
    protected onApproverPicked(value: unknown): void {
        this.approverSelect()?.selectedValue.set(null);
        const candidate = this.candidates().find((member) => member.id === value);
        if (candidate) this.pickMember(candidate);
    }

    protected removeMember(id: number | null): void {
        if (this.approversLocked() || id === null) return;
        this.pickedIds.update((ids) => ids.filter((pickedId) => pickedId !== id));
        this.listedApprovers.update((listed) => listed.filter((approver) => approver.id !== id));
        this.notifyExternalChange();
    }

    protected clearMembers(): void {
        if (this.approversLocked()) return;
        this.pickedIds.set([]);
        this.listedApprovers.set([]);
        this.notifyExternalChange();
    }

    protected initializeForm(): FormGroup {
        const node = this.node();
        const timeoutEnabled = node.data.timeout_enabled === true;
        const storedSeconds = node.data.timeout_seconds ?? null;
        const form = this.fb.group({
            node_name: [node.node_name, this.createNodeNameValidators()],
            message: [node.data.message ?? '', Validators.maxLength(MESSAGE_MAX_LENGTH)],
            response_type: [node.data.response_type ?? 'boolean'],
            choices: this.fb.nonNullable.control<string[]>([...(node.data.choices ?? [])]),
            allow_multiple_choices: [node.data.allow_multiple_choices ?? false],
            input_map: this.fb.array([]),
            output_variable_path: [node.output_variable_path || ''],
            timeout_unit: this.fb.nonNullable.control<TimeoutUnit>(
                !timeoutEnabled ? 'forever' : storedSeconds === null ? 'days' : largestWaitUnit(storedSeconds)
            ),
            // No validator, like the option checks: a wait out of range never blocks the panel save, the flow save
            // refuses it.
            timeout_seconds: this.fb.control<number | null>(timeoutEnabled ? storedSeconds : null),
        });
        const { choices, timeout_unit: timeoutUnit, timeout_seconds: timeoutSeconds } = form.controls;
        form.controls.response_type.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((responseType) => {
            // A Choices form starts with two empty rows to fill in.
            if (responseType === 'choices' && filledChoices(choices.value).length === 0) choices.setValue(['', '']);
        });
        // A new unit keeps the number, within the unit's range; leaving Forever starts at 1.
        let previousUnit = timeoutUnit.value;
        timeoutUnit.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((unit) => {
            const seconds = timeoutSeconds.value;
            const amount =
                previousUnit === 'forever' || seconds === null ? 1 : seconds / WAIT_UNIT_SECONDS[previousUnit];
            previousUnit = unit;
            timeoutSeconds.setValue(
                unit === 'forever' ? null : clampWaitAmount(amount, unit) * WAIT_UNIT_SECONDS[unit]
            );
        });
        this.initializeInputMap(form, node.input_map);
        this.pickedIds.set([...(node.data.approver_user_ids ?? [])]);
        this.listedApprovers.set([...(node.data.approvers ?? [])]);
        return form;
    }

    /**
     * The ports follow the form and the Timeout; `FlowService.updateNode` drops the connections of the ports the node
     * no longer has.
     */
    protected createUpdatedNode(): HumanApprovalNodeModel {
        const node = this.node();
        const value = this.form.getRawValue();
        const responseType: HumanApprovalResponseType = value.response_type ?? 'boolean';
        const isChoices = responseType === 'choices';
        const timeoutEnabled = value.timeout_unit !== 'forever';
        const data: HumanApprovalNodeData = {
            ...node.data,
            message: value.message ?? '',
            approver_user_ids: [...this.pickedIds()],
            approvers: this.savedApprovers(),
            response_type: responseType,
            choices: isChoices ? filledChoices(value.choices ?? []) : [],
            allow_multiple_choices: isChoices && value.allow_multiple_choices === true,
            timeout_enabled: timeoutEnabled,
            timeout_seconds: timeoutEnabled ? (value.timeout_seconds ?? null) : null,
        };
        return {
            ...node,
            node_name: value.node_name,
            input_map: inputMapFromRows(this.inputMapPairs.getRawValue()),
            output_variable_path: value.output_variable_path || null,
            data,
            ports: generatePortsForNode(node.id, NodeType.HUMAN_APPROVAL, data),
            size: { ...node.size, height: getHumanApprovalNodeHeight(data) },
        };
    }

    private pickMember(candidate: ApproverCandidate): void {
        if (this.approversLocked() || this.pickedIds().includes(candidate.id)) return;
        this.pickedIds.update((ids) => [...ids, candidate.id]);
        this.listedApprovers.update((listed) => [
            ...listed.filter((approver) => approver.id !== candidate.id),
            { id: candidate.id, name: candidate.name, email: candidate.email },
        ]);
        this.notifyExternalChange();
    }

    /** The names kept on the node for the listed members, in the order of `approver_user_ids`. */
    private savedApprovers(): ListedApprover[] {
        const byId = new Map(this.listedApprovers().map((approver) => [approver.id, approver]));
        const listed = this.pickedIds().flatMap((id) => byId.get(id) ?? []);
        return [...listed, ...this.listedApprovers().filter((approver) => approver.id === null)];
    }

    private loadCandidates(): void {
        this.candidatesRequest?.unsubscribe();
        const graphId = this.graphId();
        if (graphId == null || this.approversLocked()) return;
        this.candidatesFailed.set(false);
        this.candidatesRequest = this.flowsApi
            .getApproverCandidates(graphId, this.searchQuery)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (candidates) => this.candidates.set(candidates),
                error: () => {
                    this.candidates.set([]);
                    this.candidatesFailed.set(true);
                },
            });
    }

    private cancelSearchTimer(): void {
        if (this.searchTimer !== null) {
            clearTimeout(this.searchTimer);
            this.searchTimer = null;
        }
    }

    private initializeInputMap(form: FormGroup, inputMap: Record<string, unknown>): void {
        const inputMapArray = form.get('input_map') as FormArray;
        const entries = Object.entries(inputMap ?? {});
        if (entries.length === 0) {
            inputMapArray.push(this.fb.group({ key: [''], value: ['variables.'] }));
            return;
        }
        for (const [key, value] of entries) {
            inputMapArray.push(this.fb.group({ key: [key, Validators.required], value: [value, Validators.required] }));
        }
    }
}
