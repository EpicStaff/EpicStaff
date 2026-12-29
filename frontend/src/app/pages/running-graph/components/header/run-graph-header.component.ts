import { Dialog } from '@angular/cdk/dialog';
import {
    ChangeDetectionStrategy,
    Component,
    ElementRef,
    EventEmitter,
    Input,
    OnChanges,
    OnDestroy,
    Output,
    SimpleChanges,
    viewChild,
} from '@angular/core';
import { MatBadgeModule } from '@angular/material/badge';
import { MatButtonModule } from '@angular/material/button';
import { MatTooltip } from '@angular/material/tooltip';
import { Router, RouterModule } from '@angular/router';
import {
    AppSvgIconComponent,
    GraphSessionStatusBadgeComponent,
    HiddenItemLockComponent,
    largeDialogShellConfig,
    StatusBadgeComponent,
} from '@shared/components';
import { DATE_TIME_FORMAT_24H } from '@shared/constants';
import { HasEntityActionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, isTerminalSessionStatus, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { forkJoin, Subject, Subscription, switchMap, takeUntil, tap } from 'rxjs';

import { FlowSessionsListComponent } from '../../../../features/flows/components/flow-sessions-dialog/flow-sessions-list.component';
import {
    getHiddenStartedByFlowText,
    getSessionRunType,
    getStartedByFlowLink,
    getTriggerDisplay,
    SESSION_RUN_TYPE_LABELS,
    StartedByFlowLink,
    TriggerDisplay,
    UNKNOWN_TRIGGER_DISPLAY,
} from '../../../../features/flows/components/flow-sessions-dialog/trigger-display.constants';
import { GraphDto } from '../../../../features/flows/models/graph.model';
import { GraphSessionLight, GraphSessionService } from '../../../../features/flows/services/flows-sessions.service';
import { StopButtonComponent } from '../../../../shared/components/stop-button/stop-button.component';
import { RunGraphPageService } from '../../services/run-graph-page.service';
import { MemoriesSidebarComponent } from '../memory-sidebar/components/memory-sidebar/memory-sidebar.component';
import { MemoryService } from '../memory-sidebar/service/memory.service';
import { SessionIdSwitcherComponent } from '../session-id-switcher/session-id-switcher.component';
import { SessionFilesButtonComponent } from './session-files-button/session-files-button.component';

@Component({
    selector: 'app-running-graph-header',
    imports: [
        RouterModule,
        MatButtonModule,
        MatBadgeModule,
        UserDatePipe,
        AppSvgIconComponent,
        GraphSessionStatusBadgeComponent,
        HiddenItemLockComponent,
        StatusBadgeComponent,
        MemoriesSidebarComponent,
        SessionFilesButtonComponent,
        StopButtonComponent,
        SessionIdSwitcherComponent,
        HasEntityActionDirective,
        MatTooltip,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './run-graph-header.component.html',
    styleUrls: ['./run-graph-header.component.scss'],
    changeDetection: ChangeDetectionStrategy.Eager,
})
export class RunningGraphHeaderComponent implements OnChanges, OnDestroy {
    @Input() graphId: number | null = null;
    @Input() sessionId: string | null | undefined = null;
    @Input() graphName: string | null | undefined = null;
    @Input() sessionStatus: GraphSessionStatus | null = null;
    @Input() graphData: GraphDto | null = null;
    @Output() stopSession = new EventEmitter<void>();

    // The memories sidebar takes the focus when it opens and hands it back to this button when it closes.
    private readonly memoriesButton = viewChild.required('memoriesButton', { read: ElementRef<HTMLButtonElement> });
    private readonly memoriesSidebar = viewChild.required(MemoriesSidebarComponent);

    public readonly DATE_TIME_FORMAT_24H = DATE_TIME_FORMAT_24H;
    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    public showMemoriesSidebar = false;
    public sessions: GraphSessionLight[] = [];
    public currentSession: GraphSessionLight | null = null;
    public previousSessionId: number | null = null;
    public nextSessionId: number | null = null;

    private readonly destroy$ = new Subject<void>();
    private currentSessionSubscription: Subscription | null = null;

    get canStop(): boolean {
        return this.sessionStatus !== null && !isTerminalSessionStatus(this.sessionStatus);
    }

    get triggerDisplay(): TriggerDisplay {
        const trigger = this.currentSession?.trigger;
        if (!trigger) return { ...UNKNOWN_TRIGGER_DISPLAY, label: 'Unknown' };
        return getTriggerDisplay(trigger.trigger_type);
    }

    get startedByLink(): StartedByFlowLink | null {
        return getStartedByFlowLink(this.currentSession?.trigger);
    }

    get hiddenStartedByText(): string | null {
        return getHiddenStartedByFlowText(this.currentSession?.trigger);
    }

    /** Empty until the current session is loaded, so the row does not flash "Live" for a test run. */
    get runTypeLabel(): string {
        const session = this.currentSession;
        return session ? SESSION_RUN_TYPE_LABELS[getSessionRunType(session.trigger)] : '';
    }

    constructor(
        private runGraphPageService: RunGraphPageService,
        private memoryService: MemoryService,
        private dialog: Dialog,
        private router: Router,
        private graphSessionService: GraphSessionService
    ) {}

    public ngOnChanges(changes: SimpleChanges): void {
        const graphIdChanged = !!changes['graphId'] && this.graphId != null && isFinite(this.graphId);
        const sessionIdChanged = !!changes['sessionId'] && !changes['sessionId'].firstChange;
        if (graphIdChanged || sessionIdChanged) {
            this.loadSessions();
        }
        if (changes['sessionId']) {
            this.loadCurrentSession();
        }
    }

    public ngOnDestroy(): void {
        this.destroy$.next();
        this.destroy$.complete();
    }

    public onSessionSelected(sessionId: string): void {
        if (!this.graphId || sessionId === this.sessionId) return;
        this.router.navigate(['graph', this.graphId, 'session', sessionId]);
    }

    private loadSessions(): void {
        if (this.graphId == null || !isFinite(this.graphId)) return;
        this.graphSessionService
            .getSessionsByGraphId(this.graphId, false)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (response) => {
                    this.sessions = (response.results as GraphSessionLight[]).sort(
                        (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
                    );
                },
            });
    }

    private loadCurrentSession(): void {
        this.currentSessionSubscription?.unsubscribe();
        this.currentSession = null;
        this.previousSessionId = null;
        this.nextSessionId = null;
        if (!this.sessionId) return;
        this.currentSessionSubscription = this.graphSessionService
            .getSessionLightById(this.sessionId)
            .pipe(
                tap((session) => (this.currentSession = session)),
                switchMap((session) =>
                    forkJoin([
                        this.graphSessionService.getAdjacentSessionId(session, 'older'),
                        this.graphSessionService.getAdjacentSessionId(session, 'newer'),
                    ])
                ),
                takeUntil(this.destroy$)
            )
            .subscribe({
                next: ([previousSessionId, nextSessionId]) => {
                    this.previousSessionId = previousSessionId;
                    this.nextSessionId = nextSessionId;
                },
            });
    }

    get memories() {
        return this.runGraphPageService.getMemories();
    }

    get memoriesCount(): number {
        return this.memories.length;
    }

    toggleMemoriesSidebar(): void {
        if (this.showMemoriesSidebar) {
            this.closeSidebar();
            return;
        }
        this.showMemoriesSidebar = true;
        this.memoriesSidebar().focusWhenOpen();
    }

    closeSidebar(): void {
        if (!this.showMemoriesSidebar) return;
        this.showMemoriesSidebar = false;
        this.memoriesButton().nativeElement.focus();
    }
    openSessionsDialog(): void {
        if (this.graphData) {
            this.dialog.open(FlowSessionsListComponent, largeDialogShellConfig({ data: { flow: this.graphData } }));
        }
    }

    handleDeleteMemory(memoryId: string): void {
        this.memoryService.deleteMemory(memoryId).subscribe({
            next: () => {
                // On successful deletion, update local state
                this.runGraphPageService.deleteMemory(memoryId);
                // its delete button went with it
                this.memoriesSidebar().focus();
            },
            error: (error) => {
                console.error('Error deleting memory:', error);
                // Could add error handling or notification here
            },
        });
    }
}
