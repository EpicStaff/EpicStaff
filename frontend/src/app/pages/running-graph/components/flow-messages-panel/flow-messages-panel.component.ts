import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    ElementRef,
    EventEmitter,
    inject,
    Input,
    input,
    OnChanges,
    OnDestroy,
    OnInit,
    Output,
    SimpleChanges,
    viewChild,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import { StopButtonComponent } from '@shared/components';
import { HasEntityActionDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, isTerminalSessionStatus, ResourceCode } from '@shared/models';
import { Subject, takeUntil } from 'rxjs';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { GraphSessionLight, GraphSessionService } from '../../../../features/flows/services/flows-sessions.service';
import { ToastService } from '../../../../services/notifications';
import { AppSvgIconComponent } from '../../../../shared/components/app-svg-icon/app-svg-icon.component';
import { KeymapService } from '../../../../visual-programming/services/keymap.service';
import { GraphMessagesComponent } from '../graph-messages/graph-messages.component';
import { SessionIdSwitcherComponent } from '../session-id-switcher/session-id-switcher.component';

@Component({
    selector: 'app-flow-messages-panel',
    imports: [
        MatButtonModule,
        MatTooltipModule,
        GraphMessagesComponent,
        AppSvgIconComponent,
        StopButtonComponent,
        SessionIdSwitcherComponent,
        HasEntityActionDirective,
    ],
    templateUrl: './flow-messages-panel.component.html',
    styleUrls: ['./flow-messages-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowMessagesPanelComponent implements OnInit, OnChanges, OnDestroy {
    @Input() graphId: number | null = null;
    @Input() sessionId: string | null = null;
    /** The flow whose sessions are shown; its own actions decide whether Stop is offered. */
    readonly graph = input<GraphDto | null>(null);
    @Output() close = new EventEmitter<void>();
    @Output() sessionSelected = new EventEmitter<string>();

    private readonly closeButton = viewChild.required<ElementRef<HTMLButtonElement>>('closeButton');
    private readonly graphMessages = viewChild(GraphMessagesComponent);

    public sessions: GraphSessionLight[] = [];
    public selectedSessionId: string | null = null;
    public sessionsLoaded = false;

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
    protected readonly keymap = inject(KeymapService);

    private readonly destroy$ = new Subject<void>();

    /** Moves the keyboard focus into the panel, for its host to call when it opens the panel. */
    public focus(): void {
        this.closeButton().nativeElement.focus();
    }

    constructor(
        private readonly graphSessionService: GraphSessionService,
        private readonly cdr: ChangeDetectorRef,
        private readonly router: Router,
        private readonly toast: ToastService
    ) {}

    public ngOnInit(): void {
        this.selectedSessionId = this.sessionId;
        this.sessionsLoaded = false;
        this.loadSessions();

        this.graphSessionService.sessionsChanged$.pipe(takeUntil(this.destroy$)).subscribe(() => this.loadSessions());
    }

    public ngOnChanges(changes: SimpleChanges): void {
        if (changes['sessionId'] && !changes['sessionId'].firstChange) {
            const newSessionId = changes['sessionId'].currentValue as string | null;
            if (newSessionId !== this.selectedSessionId) {
                this.selectedSessionId = newSessionId;
                this.sessionsLoaded = false;
                this.loadSessions();
            }
        }
        if (changes['graphId'] && !changes['graphId'].firstChange) {
            this.sessionsLoaded = false;
            this.loadSessions();
        }
    }

    public ngOnDestroy(): void {
        this.destroy$.next();
        this.destroy$.complete();
    }

    public onSessionChange(sessionId: string): void {
        this.selectedSessionId = sessionId;
        this.sessionSelected.emit(sessionId);
    }

    public get canStopSelectedSession(): boolean {
        const session = this.sessions.find((s) => s.id.toString() === this.selectedSessionId);
        return !!session && !isTerminalSessionStatus(session.status);
    }

    public onSessionStatusChanged(status: GraphSessionStatus): void {
        if (!this.selectedSessionId) return;
        const sessionId = Number(this.selectedSessionId);
        this.sessions = this.sessions.map((s) => (s.id === sessionId ? { ...s, status } : s));
        this.cdr.markForCheck();
    }

    public onStopSession(): void {
        if (!this.selectedSessionId) return;
        const sessionId = Number(this.selectedSessionId);
        this.graphSessionService
            .stopSessionById(sessionId)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: () => {
                    this.sessions = this.sessions.map((s) =>
                        s.id === sessionId
                            ? { ...s, status: GraphSessionStatus.STOP, finished_at: new Date().toISOString() }
                            : s
                    );
                    this.graphMessages()?.markStopped();
                    this.cdr.markForCheck();
                },
                error: () => {
                    this.toast.error('Failed to stop session');
                },
            });
    }

    public openSessionPage(): void {
        if (this.graphId && this.selectedSessionId) {
            const url = this.router.serializeUrl(
                this.router.createUrlTree(['graph', this.graphId, 'session', this.selectedSessionId])
            );
            window.open(url, '_blank');
        }
    }

    private loadSessions(): void {
        const graphId = this.graphId;
        if (graphId == null || !isFinite(graphId)) return;

        this.graphSessionService
            .getSessionsByGraphId(graphId, false)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (response) => {
                    this.sessions = (response.results as GraphSessionLight[]).sort(
                        (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
                    );

                    const selectedStillExists =
                        this.selectedSessionId && this.sessions.some((s) => s.id.toString() === this.selectedSessionId);

                    if (!selectedStillExists) {
                        if (this.sessions.length > 0) {
                            this.selectedSessionId = this.sessions[0].id.toString();
                            this.sessionSelected.emit(this.selectedSessionId);
                        } else {
                            this.selectedSessionId = null;
                            this.sessionSelected.emit('');
                        }
                    }

                    this.sessionsLoaded = true;
                    this.cdr.markForCheck();
                },
            });
    }
}
