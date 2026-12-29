import { CdkScrollable } from '@angular/cdk/scrolling';
import { CommonModule } from '@angular/common';
import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    EventEmitter,
    inject,
    Input,
    input,
    OnChanges,
    Output,
    signal,
    SimpleChanges,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CheckboxComponent,
    GraphSessionStatusBadgeComponent,
    HiddenItemLockComponent,
    IconButtonComponent,
    LoadingSpinnerComponent,
    StatusBadgeComponent,
    StopButtonComponent,
} from '@shared/components';
import { DATE_FORMAT, TIME_FORMAT_24H } from '@shared/constants';
import { HasEntityActionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, DateRangeFilter, GraphSessionStatus, isTerminalSessionStatus, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { canOnEntity } from '@shared/utils';
import { GraphMessagesComponent } from 'src/app/pages/running-graph/components/graph-messages/graph-messages.component';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GraphDto } from '../../models/graph.model';
import {
    DurationFilter,
    GraphSessionLight,
    SessionRunType,
    SessionTrigger,
    TriggerType,
} from '../../services/flows-sessions.service';
import { DatePickerDropdownComponent } from './date-picker-dropdown.component';
import { DurationFilterDropdownComponent } from './duration-filter-dropdown.component';
import { FlowNameFilterDropdownComponent } from './flow-name-filter-dropdown.component';
import { FlowSessionStatusFilterDropdownComponent } from './flow-session-status-filter-dropdown.component';
import { FlowSessionTypeFilterDropdownComponent } from './flow-session-type-filter-dropdown.component';
import {
    getHiddenStartedByFlowText,
    getSessionRunType,
    getStartedByFlowLink,
    getTriggerDisplay,
    SESSION_RUN_TYPE_LABELS,
    SessionRef,
    StartedByFlowLink,
    TriggerDisplay,
    UNKNOWN_TRIGGER_DISPLAY,
} from './trigger-display.constants';
import { TriggerFilterDropdownComponent } from './trigger-filter-dropdown.component';
@Component({
    selector: 'app-flow-sessions-table',
    imports: [
        CdkScrollable,
        CommonModule,
        UserDatePipe,
        CheckboxComponent,
        AppSvgIconComponent,
        GraphSessionStatusBadgeComponent,
        HiddenItemLockComponent,
        StatusBadgeComponent,
        LoadingSpinnerComponent,
        IconButtonComponent,
        StopButtonComponent,
        GraphMessagesComponent,
        FlowSessionStatusFilterDropdownComponent,
        FlowNameFilterDropdownComponent,
        DurationFilterDropdownComponent,
        HasEntityActionDirective,
        MatTooltipModule,
        TooltipOnOverflowDirective,
        DatePickerDropdownComponent,
        TriggerFilterDropdownComponent,
        FlowSessionTypeFilterDropdownComponent,
        ButtonComponent,
        RouterLink,
    ],
    template: `
        <!-- cdkScrollable: the column filter lists follow the table when it scrolls sideways. -->
        <div
            class="sessions-table-wrapper"
            cdkScrollable
            [class.has-flow-name]="showFlowName"
        >
            <table>
                <thead>
                    <tr>
                        @if (canSelectSessions()) {
                            <th class="col-select">
                                <app-checkbox
                                    [checked]="areAllSelected()"
                                    [disabled]="isLoading || sessions.length === 0"
                                    (changed)="toggleSelectAll($event)"
                                    id="select-all-checkbox"
                                    ariaLabel="Select all sessions"
                                ></app-checkbox>
                            </th>
                        }
                        <th class="col-id">ID</th>
                        <th class="col-type">
                            <app-flow-session-type-filter-dropdown
                                [value]="runTypeFilter"
                                (valueChange)="runTypeFilterChange.emit($event)"
                            ></app-flow-session-type-filter-dropdown>
                        </th>
                        <th class="col-status">
                            <app-flow-session-status-filter-dropdown
                                [value]="statusFilter"
                                (valueChange)="statusFilterChange.emit($event)"
                            >
                            </app-flow-session-status-filter-dropdown>
                        </th>
                        @if (showFlowName) {
                            <th class="col-flow">
                                <app-flow-name-filter-dropdown
                                    [flows]="flows"
                                    [value]="flowNameFilter"
                                    (valueChange)="flowNameFilterChange.emit($event)"
                                ></app-flow-name-filter-dropdown>
                            </th>
                        }
                        <th class="col-trigger">
                            <app-trigger-filter-dropdown
                                [value]="trigger"
                                (valueChange)="triggerFilterChange.emit($event)"
                            ></app-trigger-filter-dropdown>
                        </th>
                        <th class="col-created">
                            @if (showDateFilter) {
                                <app-created-at-filter-dropdown
                                    [value]="dateFilter"
                                    (valueChange)="dateFilterChange.emit($event)"
                                >
                                    Created At
                                </app-created-at-filter-dropdown>
                            } @else {
                                Created At
                            }
                        </th>
                        @if (!showDurationFilter()) {
                            <th class="col-finished">Finished At</th>
                        }
                        <th class="col-duration">
                            @if (showDurationFilter()) {
                                <app-duration-filter-dropdown
                                    [value]="durationFilter"
                                    (valueChange)="durationFilterChange.emit($event)"
                                ></app-duration-filter-dropdown>
                            } @else {
                                Duration
                            }
                        </th>
                        <th class="col-actions actions">Actions</th>
                    </tr>
                </thead>
                <tbody>
                    @if (isLoading) {
                        <tr>
                            <td
                                [attr.colspan]="colspan"
                                style="text-align: center; padding: 40px;"
                            >
                                <app-loading-spinner
                                    size="md"
                                    message="Loading sessions..."
                                />
                            </td>
                        </tr>
                    } @else if (showEmptyState) {
                        <tr>
                            <td
                                [attr.colspan]="colspan"
                                style="text-align: center; padding: 40px;"
                            >
                                <div class="no-sessions-message">
                                    <p>No sessions found for the selected filters.</p>
                                    <small>Try adjusting your filter criteria or create a new session.</small>
                                </div>
                            </td>
                        </tr>
                    } @else {
                        @for (session of sessions; track trackById($index, session)) {
                            <tr
                                [attr.data-test]="'session-row-' + session.id"
                                [class.row-expanded]="!externalPreview && expandedSessionId() === session.id"
                            >
                                @if (canSelectSessions()) {
                                    <td class="col-select">
                                        <app-checkbox
                                            [checked]="isSelected(session.id)"
                                            (changed)="toggleSelection(session.id, $event)"
                                            [id]="'session-checkbox-' + session.id"
                                            [ariaLabel]="'Select session ' + session.id"
                                        ></app-checkbox>
                                    </td>
                                }
                                <td class="col-id">{{ session.id }}</td>
                                <td
                                    class="col-type"
                                    [class.col-type--live]="getRunType(session.trigger) === 'live'"
                                >
                                    {{ runTypeLabels[getRunType(session.trigger)] }}
                                </td>
                                <td
                                    class="col-status"
                                    data-test="session-status"
                                >
                                    <app-graph-session-status-badge
                                        [status]="session.status"
                                        [short]="true"
                                    />
                                </td>
                                @if (showFlowName) {
                                    <td class="col-flow flow-link-td">
                                        <a
                                            class="flow-link"
                                            [routerLink]="['/flows', session.graph_id]"
                                            [matTooltip]="session.graph_name"
                                        >
                                            <app-svg-icon
                                                icon="flow"
                                                size="14px"
                                                class="flow-link-icon"
                                            ></app-svg-icon>
                                            <span class="flow-link-name">{{ session.graph_name }}</span>
                                        </a>
                                    </td>
                                }
                                <td class="col-trigger">
                                    @if (getStartedByLink(session.trigger); as startedBy) {
                                        <a
                                            class="trigger-link"
                                            [href]="getStartedByHref(startedBy)"
                                            [matTooltip]="startedBy.text"
                                            appTooltipOnOverflow=".status-badge__label"
                                            (click)="onStartedByClick($event, startedBy)"
                                        >
                                            <app-status-badge
                                                [label]="startedBy.text"
                                                [tone]="getTriggerChip(session.trigger).tone"
                                                [icon]="getTriggerChip(session.trigger).icon"
                                                [outlined]="true"
                                                [truncate]="true"
                                                [overflowTooltip]="false"
                                            />
                                        </a>
                                    } @else if (getHiddenStartedByText(session.trigger); as hiddenStartedBy) {
                                        <app-status-badge
                                            [label]="hiddenStartedBy"
                                            [tone]="getTriggerChip(session.trigger).tone"
                                            [icon]="getTriggerChip(session.trigger).icon"
                                            [truncate]="true"
                                        />
                                        <app-hidden-item-lock kind="flow" />
                                    } @else {
                                        <app-status-badge
                                            [label]="getTriggerChip(session.trigger).label"
                                            [tone]="getTriggerChip(session.trigger).tone"
                                            [icon]="getTriggerChip(session.trigger).icon"
                                            [truncate]="true"
                                        />
                                    }
                                </td>
                                <td class="col-created cell-date">
                                    {{ session.created_at | userDate: DATE_FORMAT }},
                                    <span class="cell-date__time">{{
                                        session.created_at | userDate: TIME_FORMAT_24H
                                    }}</span>
                                </td>
                                @if (!showDurationFilter()) {
                                    <td class="col-finished cell-date">
                                        @if (session.finished_at) {
                                            {{ session.finished_at | userDate: DATE_FORMAT }},
                                            <span class="cell-date__time">{{
                                                session.finished_at | userDate: TIME_FORMAT_24H
                                            }}</span>
                                        } @else {
                                            Active
                                        }
                                    </td>
                                }
                                <td class="col-duration">{{ getDuration(session) }}</td>
                                <td class="col-actions">
                                    <div class="actions-container">
                                        <app-button
                                            mod="small"
                                            class="view-btn"
                                            type="primary"
                                            (click)="togglePreview(session.id)"
                                        >
                                            {{ expandedSessionId() === session.id ? 'Hide' : 'Preview' }}
                                        </app-button>
                                        <button
                                            type="button"
                                            class="icon-img-btn"
                                            data-test="session-view-button"
                                            aria-label="View session"
                                            matTooltip="View session"
                                            matTooltipPosition="above"
                                            (click)="viewSession.emit(session.id)"
                                        >
                                            <img
                                                src="assets/icons/ui/session-arrow.svg"
                                                alt=""
                                                class="arrow-icon"
                                            />
                                        </button>
                                        <!-- Stopping needs Use on the session's flow, deleting needs Delete; rows of many flows ask the role. -->
                                        @if (canStop(session.status)) {
                                            <app-stop-button
                                                *appHasEntityAction="[flow ?? {}, ActionCode.Use, ResourceCode.Flows]"
                                                variant="stop"
                                                tooltip="Stop session"
                                                (triggered)="stopSession.emit(session.id)"
                                            />
                                        }
                                        <ng-container
                                            *appHasEntityAction="[flow ?? {}, ActionCode.Delete, ResourceCode.Flows]"
                                        >
                                            @if (!canStop(session.status)) {
                                                <app-icon-button
                                                    data-test="session-delete-button"
                                                    icon="x"
                                                    ariaLabel="Delete session"
                                                    tooltip="Delete session"
                                                    (onClick)="deleteSelected.emit([session.id])"
                                                ></app-icon-button>
                                            }
                                        </ng-container>
                                    </div>
                                </td>
                            </tr>
                            @if (!externalPreview && expandedSessionId() === session.id) {
                                <tr class="preview-row">
                                    <td
                                        [attr.colspan]="colspan"
                                        class="preview-cell"
                                    >
                                        <div class="preview-content">
                                            <app-graph-messages
                                                [graphId]="flow?.id ?? session.graph_id"
                                                [sessionId]="session.id.toString()"
                                                [compact]="true"
                                            ></app-graph-messages>
                                        </div>
                                    </td>
                                </tr>
                            }
                        }
                    }
                </tbody>
            </table>
        </div>
    `,
    styleUrls: ['./flow-sessions-table.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowSessionsTableComponent implements OnChanges {
    @Input() sessions: GraphSessionLight[] = [];
    @Input() flow?: GraphDto;
    @Input() isLoading: boolean = false;
    @Input() showEmptyState: boolean = false;
    @Input() showFlowName: boolean = false;
    public readonly showDurationFilter = input(false);
    @Input() sortable: boolean = false;
    @Input() sortOrder: 'asc' | 'desc' = 'desc';
    @Input() statusFilter: string[] = ['all'];

    @Input() selectedIds: Set<number> = new Set();
    @Input() flows: { id: number; name: string }[] = [];
    @Input() flowNameFilter: string[] = [];
    @Input() trigger: TriggerType[] = [];
    @Input() runTypeFilter: SessionRunType[] = [];
    @Input() durationFilter: DurationFilter | null = null;

    @Input() externalPreview: boolean = false;
    @Input() activePreviewId: number | null = null;
    @Input() showDateFilter: boolean = false;
    @Input() dateFilter: DateRangeFilter | null = null;

    @Output() deleteSelected = new EventEmitter<number[]>();
    @Output() viewSession = new EventEmitter<number>();
    /** A plain click on a "Started by flow" link; the host navigates (a dialog must close first). */
    @Output() viewStartingSession = new EventEmitter<SessionRef>();
    @Output() stopSession = new EventEmitter<number>();
    @Output() sortChange = new EventEmitter<'asc' | 'desc'>();
    @Output() statusFilterChange = new EventEmitter<string[]>();
    @Output() flowNameFilterChange = new EventEmitter<string[]>();
    @Output() triggerFilterChange = new EventEmitter<TriggerType[]>();
    @Output() runTypeFilterChange = new EventEmitter<SessionRunType[]>();
    @Output() durationFilterChange = new EventEmitter<DurationFilter | null>();
    @Output() selectedIdsChange = new EventEmitter<Set<number>>();
    @Output() previewSession = new EventEmitter<number | null>();
    @Output() dateFilterChange = new EventEmitter<DateRangeFilter | null>();

    public expandedSessionId = signal<number | null>(null);

    public readonly GraphSessionStatus = GraphSessionStatus;

    private readonly router = inject(Router);

    constructor(
        private readonly cdr: ChangeDetectorRef,
        private perms: PermissionsService
    ) {}

    public get colspan(): number {
        return (
            7 + (this.showFlowName ? 1 : 0) + (this.showDurationFilter() ? 0 : 1) + (this.canSelectSessions() ? 1 : 0)
        );
    }

    public ngOnChanges(changes: SimpleChanges): void {
        if (changes['activePreviewId'] && this.externalPreview) {
            this.expandedSessionId.set(this.activePreviewId);
            this.cdr.markForCheck();
        }
    }

    public togglePreview(sessionId: number): void {
        const newId = this.expandedSessionId() === sessionId ? null : sessionId;
        this.expandedSessionId.set(newId);
        if (this.externalPreview) {
            this.previewSession.emit(newId);
        }
        this.cdr.markForCheck();
    }

    /** Selected sessions are exported (Export on the flow) or deleted (Delete on the flow). */
    public canSelectSessions(): boolean {
        const flow = this.flow ?? {};
        return [ActionCode.Export, ActionCode.Delete].some((action) =>
            canOnEntity(flow, action, this.perms, ResourceCode.Flows)
        );
    }

    isSelected(id: number): boolean {
        return this.selectedIds.has(id);
    }

    toggleSelection(id: number, checked: boolean): void {
        const next = new Set(this.selectedIds);
        checked ? next.add(id) : next.delete(id);
        this.selectedIdsChange.emit(next);
        this.cdr.markForCheck();
    }

    areAllSelected(): boolean {
        return this.sessions.length > 0 && this.sessions.every((s) => this.selectedIds.has(s.id));
    }

    toggleSelectAll(checked: boolean): void {
        const next = new Set(this.selectedIds);
        if (checked) {
            this.sessions.forEach((s) => next.add(s.id));
        } else {
            this.sessions.forEach((s) => next.delete(s.id));
        }
        this.selectedIdsChange.emit(next);
        this.cdr.markForCheck();
    }

    canStop(status: GraphSessionStatus) {
        return !isTerminalSessionStatus(status);
    }

    trackById(_: number, item: GraphSessionLight) {
        return item.id;
    }

    public toggleSort(): void {
        this.sortChange.emit(this.sortOrder === 'desc' ? 'asc' : 'desc');
    }

    // An unfinished session shows no running count: the table learns about the finish only from
    // the parent's periodic status polling, so a count against the browser clock overshoots and
    // then jumps back once finished_at arrives.
    public getDuration(session: GraphSessionLight): string {
        if (!session.finished_at) return 'Ongoing';
        const start = new Date(session.created_at).getTime();
        const end = new Date(session.finished_at).getTime();
        const diffMs = Math.max(0, end - start);
        const totalSeconds = Math.floor(diffMs / 1000);
        const hours = Math.floor(totalSeconds / 3600);
        const minutes = Math.floor((totalSeconds % 3600) / 60);
        const seconds = totalSeconds % 60;
        if (hours > 0) return `${hours}h ${minutes}m`;
        if (minutes > 0) return `${minutes}m ${seconds}s`;
        return `${seconds}s`;
    }

    public getTriggerChip(trigger: SessionTrigger | null): TriggerDisplay {
        if (!trigger) return { ...UNKNOWN_TRIGGER_DISPLAY, label: 'Unknown' };
        return getTriggerDisplay(trigger.trigger_type);
    }

    public getStartedByLink(trigger: SessionTrigger | null): StartedByFlowLink | null {
        return getStartedByFlowLink(trigger);
    }

    public getHiddenStartedByText(trigger: SessionTrigger | null): string | null {
        return getHiddenStartedByFlowText(trigger);
    }

    /** The real address, so middle-click and "open in new tab" work; a plain click goes through the output. */
    public getStartedByHref(link: StartedByFlowLink): string {
        return this.router.serializeUrl(this.router.createUrlTree(link.route));
    }

    public onStartedByClick(event: MouseEvent, link: StartedByFlowLink): void {
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        this.viewStartingSession.emit({ graphId: link.graphId, sessionId: link.sessionId });
    }

    public getRunType(trigger: SessionTrigger | null): SessionRunType {
        return getSessionRunType(trigger);
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly DATE_FORMAT = DATE_FORMAT;
    protected readonly TIME_FORMAT_24H = TIME_FORMAT_24H;
    protected readonly runTypeLabels = SESSION_RUN_TYPE_LABELS;
}
