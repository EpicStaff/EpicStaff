import { NgTemplateOutlet } from '@angular/common';
import {
    AfterViewInit,
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    effect,
    ElementRef,
    EventEmitter,
    HostListener,
    Input,
    OnChanges,
    OnDestroy,
    OnInit,
    Output,
    QueryList,
    SimpleChanges,
    ViewChild,
    ViewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import { AppSvgIconComponent } from '@shared/components';
import { GraphSessionStatus, NODE_COLORS, NODE_ICONS, NodeType } from '@shared/models';
import { runtimeNodeNameToLabel } from '@shared/utils';
import { EMPTY, forkJoin, interval, Subject, Subscription } from 'rxjs';
import { catchError, exhaustMap, map, takeUntil } from 'rxjs/operators';

import { FlowsApiService } from '../../../../features/flows/services/flows-api.service';
import {
    GraphSession,
    GraphSessionService,
    SessionUpdates,
} from '../../../../features/flows/services/flows-sessions.service';
import { ToastService } from '../../../../services/notifications';
import {
    AgentNodeStreamMessageData,
    DispatchSubflowMessageData,
    GraphMessage,
    MessageData,
    MessageType,
    StartSubflowMessageData,
    TaskNodeStreamMessageData,
} from '../../models/graph-session-message.model';
import { SessionWarningItem } from '../../models/warning-messages.model';
import { RunSessionSSEService } from '../../services/graph-session-sse.service';
import { RunGraphPageService } from '../../services/run-graph-page.service';
import { WarningMessagesComponent } from '../warning-messages/warning-messages.component';
import { ApprovalMessageComponent } from './components/approval-message/approval-message.component';
import { ClassificationDtMessageComponent } from './components/classification-dt-message/classification-dt-message.component';
import { ErrorMessageComponent } from './components/error-message/error-message.component';
import { ExtractedChunksMessageComponent } from './components/extracted-chunks/extracted-chunks-message.component';
import { FindingsMessageComponent } from './components/findings-message/findings-message.component';
import { FinishMessageComponent } from './components/finish-message/finish-message.component';
import { KeyValueMessageComponent } from './components/key-value-message/key-value-message.component';
import { LlmMessageComponent } from './components/llm-message/llm-message.component';
import { LoadingDotsComponent } from './components/loading-animation/loading-animation.component';
import { NodeStreamMessageComponent } from './components/node-stream-message/node-stream-message.component';
import { PythonMessageComponent } from './components/python-message/python-message.component';
import { StartMessageComponent } from './components/start-message/start-message.component';
import { SubgraphDispatchMessageComponent } from './components/subgraph-dispatch-message/subgraph-dispatch-message.component';
import { SubgraphFinishMessageComponent } from './components/subgraph-finish-message/subgraph-finish-message.component';
import { SubgraphStartMessageComponent } from './components/subgraph-start-message/subgraph-start-message.component';
import { RunTransitionComponent } from './components/transition/run-transition.component';
import { isMessageType } from './helper_functions/message-helper';

type MessageGroupKind = 'subgraph' | 'cdt';

interface MessageContext {
    key: string;
    index: number;
    depth: number;
    path: string[];
    isGroupStart: boolean;
    isGroupFinish: boolean;
    groupKind: MessageGroupKind | null;
    isSubgraphStart: boolean;
    isSubgraphFinish: boolean;
}

// Message types that actually render a card in the template @switch.
// Anything else (update_session_status, graph_end, future stream types like
// python_stream, etc.) creates an empty .message div and breaks the unread
// counter, so we keep it out of visibleMessageEntries.
const RENDERABLE_MESSAGE_TYPES: ReadonlySet<string> = new Set([
    MessageType.START,
    MessageType.PYTHON,
    MessageType.LLM,
    MessageType.EXTRACTED_CHUNKS,
    MessageType.ERROR,
    MessageType.FINISH,
    MessageType.TASK_NODE_STREAM,
    MessageType.AGENT_NODE_STREAM,
    MessageType.SUBGRAPH_START,
    MessageType.SUBGRAPH_FINISH,
    MessageType.SUBGRAPH_DISPATCH,
    MessageType.CONDITION_GROUP,
    MessageType.CONDITION_GROUP_MANIPULATION,
    MessageType.CLASSIFICATION_PROMPT,
    MessageType.FINDINGS,
    MessageType.KEY_VALUE,
    MessageType.APPROVAL_REQUESTED,
    MessageType.APPROVAL_DECIDED,
]);

const CDT_STEP_MESSAGE_TYPES: ReadonlySet<string> = new Set([
    MessageType.CONDITION_GROUP,
    MessageType.CLASSIFICATION_PROMPT,
    MessageType.CONDITION_GROUP_MANIPULATION,
]);

// Stream-style message types that emit many chunks per node run and get collapsed into
// a single card per node name (see updateVisibleMessages / getMessageKey below).
const STREAM_MESSAGE_TYPES: ReadonlySet<string> = new Set([
    MessageType.TASK_NODE_STREAM,
    MessageType.AGENT_NODE_STREAM,
]);

interface MessageViewEntry {
    key: string;
    message: GraphMessage;
    index: number;
    nodeName: string | null;
    subgraphName: string | null;
    hasNestedMessages: boolean;
    nestedMessagesCount: number;
    isNestedMessagesOpen: boolean;
    shouldShowTransition: boolean;
    rootKey: string | null;
    rootView: RootDrilldownView | null;
    // For TASK_NODE_STREAM / AGENT_NODE_STREAM entries: true when this run's (or a later run's)
    // `finish` or `error` message has already arrived, even if this stream message's own
    // `is_final` was never set (see isNodeStreamCompleted()).
    nodeCompleted: boolean;
}

interface RootDrilldownView {
    rootKey: string;
    groupKind: MessageGroupKind | null;
    isSubgraph: boolean;
    breadcrumbs: { key: string; label: string }[];
    filteredBreadcrumbs: { key: string; label: string; index: number }[];
    drilldownEntries: MessageViewEntry[];
    currentDrillEntry: MessageViewEntry | null;
    breadcrumbSearchTerm: string;
    breadcrumbSearchExpanded: boolean;
    hasBreadcrumbOverflow: boolean;
    isClosing: boolean;
}

const TERMINAL_STATUSES = new Set<GraphSessionStatus>([
    GraphSessionStatus.ENDED,
    GraphSessionStatus.ERROR,
    GraphSessionStatus.STOP,
    GraphSessionStatus.EXPIRED,
]);

// The server closes the live stream while a session waits for approval, so the view asks for its status instead.
const WAITING_POLL_INTERVAL_MS = 5000;

@Component({
    selector: 'app-graph-messages',
    imports: [
        NgTemplateOutlet,
        LoadingDotsComponent,
        StartMessageComponent,
        FinishMessageComponent,
        PythonMessageComponent,
        LlmMessageComponent,
        ErrorMessageComponent,
        RunTransitionComponent,
        ExtractedChunksMessageComponent,
        FindingsMessageComponent,
        KeyValueMessageComponent,
        ClassificationDtMessageComponent,
        WarningMessagesComponent,
        SubgraphStartMessageComponent,
        SubgraphDispatchMessageComponent,
        SubgraphFinishMessageComponent,
        NodeStreamMessageComponent,
        ApprovalMessageComponent,
        AppSvgIconComponent,
        MatTooltip,
    ],
    templateUrl: './graph-messages.component.html',
    styleUrls: ['./graph-messages.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [RunSessionSSEService],
})
export class GraphMessagesComponent implements OnInit, OnDestroy, OnChanges, AfterViewInit {
    readonly MessageType = MessageType;

    @Input() graphId: number | null = null;
    @Input() sessionId: string | null = null;
    @Input() compact: boolean = false;
    @Output() sessionStatusChanged = new EventEmitter<GraphSessionStatus>();
    @Output() messagesChanged = new EventEmitter<GraphMessage[]>();

    /** The waiting banner takes the Human approval node's icon and colour in the flow editor. */
    protected readonly approvalNodeIcon = NODE_ICONS[NodeType.HUMAN_APPROVAL];
    protected readonly approvalNodeColor = NODE_COLORS[NodeType.HUMAN_APPROVAL];

    // Data arrays and objects
    public session: GraphSession | null = null;

    // Animation control for messages
    public animatedIndices: { [key: number]: boolean } = {};

    // Loading state
    private isLoading = true;

    // Warning messages
    public warningMessages: SessionWarningItem[] | null = null;

    // Connection status
    public connectionStatus: 'connected' | 'connecting' | 'disconnected' | 'reconnecting' | 'manually_disconnected' =
        'disconnected';
    public reconnectAttempts: number = 0;
    public sseEnabled = false;

    // Lookup maps for quick reference

    public messages: GraphMessage[] = [];
    public visibleMessageEntries: MessageViewEntry[] = [];

    private readonly PAGE_SIZE = 20;
    private seenKeys = new Set<string>();
    private hasReconciledTerminal = false;
    private currentOffset = 0;
    public isLoadingMore = false;
    public hasMore = true;
    private loadingSubgraphIds = new Set<string>();
    private subgraphOffsets = new Map<string, number>();
    private subgraphHasMore = new Map<string, boolean>();

    private isFinishing = false;
    private finishTimer: ReturnType<typeof setTimeout> | null = null;
    private readonly DRAIN_DELAY_MS = 3000;
    private drillPaths = new Map<string, string[]>();
    private breadcrumbsByRoot = new Map<string, { key: string; label: string }[]>();
    private filteredBreadcrumbsByRoot = new Map<string, { key: string; label: string; index: number }[]>();
    private drilldownEntriesByRoot = new Map<string, MessageViewEntry[]>();
    private currentDrillEntryByRoot = new Map<string, MessageViewEntry | null>();
    private closingRootKeys = new Set<string>();
    private readonly drilldownCloseDelayMs = 220;
    private breadcrumbSearchByRoot = new Map<string, string>();
    private breadcrumbSearchExpandedByRoot = new Map<string, boolean>();
    private breadcrumbOverflowByRoot = new Map<string, boolean>();
    private breadcrumbOverflowRefreshId: number | null = null;

    private messageContexts: MessageContext[] = [];
    private messageContextByKey = new Map<string, MessageContext>();
    private messageByKey = new Map<string, GraphMessage>();
    private graphNameById = new Map<number, string>();

    private destroy$ = new Subject<void>();
    private waitingPoll: Subscription | null = null;
    /** Top-level messages the server held at the last read; a waiting session that grows past it paused again. */
    private serverMessageCount = 0;

    @ViewChild('messagesContainer')
    private messagesContainer!: ElementRef<HTMLElement>;

    @ViewChildren('breadcrumbsScroller')
    private breadcrumbScrollers!: QueryList<ElementRef<HTMLElement>>;

    public showScrollToTop = false;
    public showScrollToBottom = false;
    private autoScrollEnabled = true;
    private readonly scrollBottomThreshold = 80;
    public unseenMessageCount = 0;
    private seenMessageCount = 0;
    private lastScrollTop = 0;

    constructor(
        public sseService: RunSessionSSEService,
        private toast: ToastService,
        private router: Router,
        private cdr: ChangeDetectorRef,
        private runGraphPageService: RunGraphPageService,
        private flowService: FlowsApiService,
        private graphSessionService: GraphSessionService
    ) {
        effect(() => {
            const sseMessages = this.sseService.messages();
            this.mergeMessages(sseMessages);
            this.messagesChanged.emit(this.messages);
            this.rebuildMessageState(this.messages);
            this.checkIfFinish();
            this.cdr.markForCheck();

            if (this.autoScrollEnabled) {
                this.unseenMessageCount = 0;
                if (this.messages.length > 0) {
                    requestAnimationFrame(() => this.scrollToBottom());
                }
            } else {
                // Invariant: unseenMessageCount and seenMessageCount must both be measured in
                // visibleMessageEntries (rendered cards), never in the raw messages array — stream
                // chunks collapse into one card, so counting raw messages inflates the badge.
                const visibleCount = this.visibleMessageEntries.length;
                this.seenMessageCount = Math.min(this.seenMessageCount, visibleCount);
                this.unseenMessageCount = Math.max(0, visibleCount - this.seenMessageCount);
            }
        });

        effect(() => {
            const status = this.sseService.status();
            this.sessionStatusChanged.emit(status);
            if (status === GraphSessionStatus.WAITING_FOR_USER) {
                this.startWaitingPoll();
            } else {
                this.stopWaitingPoll();
            }
            this.checkIfFinish();
            if (TERMINAL_STATUSES.has(status)) {
                this.rebuildMessageState(this.messages);
            }
            // Bugfix: when the run reaches a terminal status, reconcile the full message list
            // from the server so any messages the realtime SSE stream missed are backfilled (once).
            if (TERMINAL_STATUSES.has(status) && !this.hasReconciledTerminal) {
                this.hasReconciledTerminal = true;
                this.reconcileMessagesFromServer();
            }
            this.cdr.markForCheck();
        });

        effect(() => {
            const memories = this.sseService.memories();
            this.runGraphPageService.setMemories(memories);
        });

        effect(() => {
            const connectionStatus = this.sseService.connectionStatus();
            this.connectionStatus = connectionStatus;
            this.cdr.markForCheck();
        });
    }

    get isProcessing(): boolean {
        const status = this.sseService.status();
        const isTerminalStatus =
            status === GraphSessionStatus.ERROR ||
            status === GraphSessionStatus.STOP ||
            status === GraphSessionStatus.ENDED ||
            status === GraphSessionStatus.EXPIRED;

        if (isTerminalStatus) {
            return false;
        }

        return this.isLoading || this.sseService.isStreaming();
    }

    get isWaitingForApproval(): boolean {
        return this.sseService.status() === GraphSessionStatus.WAITING_FOR_USER;
    }

    /** What the approvers were asked, from the latest approval request of the session; null before it has loaded. */
    get waitingApprovalMessage(): string | null {
        for (let index = this.messages.length - 1; index >= 0; index--) {
            const data = this.messages[index].message_data;
            if (data?.message_type === MessageType.APPROVAL_REQUESTED) return data.message;
        }
        return null;
    }

    public ngOnInit(): void {
        this.loadData();
    }

    public ngAfterViewInit(): void {
        this.scheduleBreadcrumbOverflowRefresh();
        this.breadcrumbScrollers.changes
            .pipe(takeUntil(this.destroy$))
            .subscribe(() => this.scheduleBreadcrumbOverflowRefresh());
    }

    public onMessagesScroll(): void {
        const el = this.messagesContainer?.nativeElement;
        if (!el) return;

        const scrollTop = el.scrollTop;
        const distanceFromBottom = el.scrollHeight - scrollTop - el.clientHeight;
        const isAtBottom = distanceFromBottom <= this.scrollBottomThreshold;
        const scrolledUp = scrollTop < this.lastScrollTop;
        this.lastScrollTop = scrollTop;

        if (scrolledUp && this.autoScrollEnabled) {
            this.autoScrollEnabled = false;
            this.seenMessageCount = this.visibleMessageEntries.length;
        }

        if (!this.autoScrollEnabled && isAtBottom) {
            this.autoScrollEnabled = true;
            this.unseenMessageCount = 0;
        } else if (!this.autoScrollEnabled) {
            this.updateSeenFromScrollPosition();
        }

        if (distanceFromBottom < 200 && this.hasMore && !this.isLoadingMore) {
            this.loadMoreMessages();
        }

        if (distanceFromBottom < 200) {
            this.drillPaths.forEach((path, rootKey) => {
                const currentKey = path[path.length - 1] ?? rootKey;
                const message = this.messageByKey.get(currentKey);
                const execId = (message?.message_data as unknown as Record<string, unknown>)?.[
                    'subgraph_execution_id'
                ] as string | undefined;
                if (execId && this.subgraphHasMore.get(execId) && !this.loadingSubgraphIds.has(execId)) {
                    this.loadMoreSubgraphPage(execId);
                }
            });
        }

        this.updateScrollButtonsVisibility();

        this.cdr.markForCheck();
    }

    private updateSeenFromScrollPosition(): void {
        const el = this.messagesContainer?.nativeElement;
        if (!el) return;

        const viewportBottom = el.getBoundingClientRect().bottom;
        const messageElements = el.querySelectorAll<HTMLElement>('.messages-list > .message');

        let visibleCount = 0;
        for (let i = 0; i < messageElements.length; i++) {
            const rect = messageElements[i].getBoundingClientRect();
            const midpoint = rect.top + rect.height / 2;
            if (midpoint <= viewportBottom) {
                visibleCount = i + 1;
            } else {
                break;
            }
        }

        if (visibleCount > this.seenMessageCount) {
            this.seenMessageCount = visibleCount;
            this.unseenMessageCount = Math.max(0, this.visibleMessageEntries.length - this.seenMessageCount);
        }
    }

    public scrollToTop(): void {
        const el = this.messagesContainer?.nativeElement;
        if (!el) return;
        if (this.autoScrollEnabled) {
            this.autoScrollEnabled = false;
            this.seenMessageCount = this.visibleMessageEntries.length;
        }
        this.updateScrollButtonsVisibility();
        this.cdr.markForCheck();
        el.scrollTo({ top: 0, behavior: 'smooth' });
        this.focusMessagesAfterScrollButton();
    }

    private scrollToBottom(): void {
        const el = this.messagesContainer?.nativeElement;
        if (!el) return;
        el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    }

    private updateScrollButtonsVisibility(): void {
        const el = this.messagesContainer?.nativeElement;
        if (!el) return;
        const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
        this.showScrollToTop = el.scrollTop > 150;
        this.showScrollToBottom = !this.autoScrollEnabled && distanceFromBottom > this.scrollBottomThreshold;
    }

    public scrollToBottomAndReengage(): void {
        this.autoScrollEnabled = true;
        this.unseenMessageCount = 0;
        this.scrollToBottom();
        this.focusMessagesAfterScrollButton();
    }

    // The scroll a button starts hides that button, so the focus moves to the messages it scrolled.
    private focusMessagesAfterScrollButton(): void {
        this.messagesContainer?.nativeElement.focus({ preventScroll: true });
    }

    public ngOnDestroy(): void {
        this.stopWaitingPoll();
        this.sseService.stopStream();
        if (this.finishTimer !== null) {
            clearTimeout(this.finishTimer);
            this.finishTimer = null;
        }
        this.destroy$.next();
        this.destroy$.complete();
        if (this.breadcrumbOverflowRefreshId !== null) {
            window.clearTimeout(this.breadcrumbOverflowRefreshId);
            this.breadcrumbOverflowRefreshId = null;
        }
    }

    public ngOnChanges(changes: SimpleChanges): void {
        if (changes['sessionId'] && !changes['sessionId'].firstChange) {
            this.destroy$.next();
            this.stopWaitingPoll();
            this.sseService.reset();
            if (this.finishTimer !== null) {
                clearTimeout(this.finishTimer);
                this.finishTimer = null;
            }
            this.isLoading = true;
            this.sseEnabled = false;
            this.session = null;
            this.animatedIndices = {};
            this.isFinishing = false;
            this.warningMessages = null;
            this.autoScrollEnabled = true;
            this.lastScrollTop = 0;
            this.showScrollToTop = false;
            this.showScrollToBottom = false;
            this.unseenMessageCount = 0;
            this.seenMessageCount = 0;
            this.messages = [];
            this.visibleMessageEntries = [];
            this.seenKeys = new Set<string>();
            this.hasReconciledTerminal = false;
            this.serverMessageCount = 0;
            this.currentOffset = 0;
            this.isLoadingMore = false;
            this.hasMore = true;
            this.loadingSubgraphIds = new Set<string>();
            this.subgraphOffsets = new Map<string, number>();
            this.subgraphHasMore = new Map<string, boolean>();
            this.drillPaths.clear();
            this.breadcrumbsByRoot.clear();
            this.filteredBreadcrumbsByRoot.clear();
            this.drilldownEntriesByRoot.clear();
            this.currentDrillEntryByRoot.clear();
            this.breadcrumbSearchByRoot.clear();
            this.breadcrumbSearchExpandedByRoot.clear();
            this.breadcrumbOverflowByRoot.clear();
            this.messageContexts = [];
            this.messageContextByKey.clear();
            this.messageByKey.clear();
            this.graphNameById.clear();
            this.cdr.markForCheck();

            if (this.sessionId) {
                this.loadData();
            }
        }
    }

    private loadData(): void {
        const graphId = this.graphId;
        if (!this.sessionId || graphId == null || !isFinite(graphId)) return;

        this.graphSessionService
            .getSessionById(+this.sessionId)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (session) => {
                    if (session.status === GraphSessionStatus.WAITING_FOR_USER) {
                        // No live stream while waiting: the server would close it at once.
                        this.sseService.setStatus(session.status);
                        this.startWaitingPoll();
                    } else if (!TERMINAL_STATUSES.has(session.status)) {
                        this.sseEnabled = true;
                        this.sseService.startStream(this.sessionId!);
                    } else {
                        this.sseService.setStatus(session.status);
                    }
                    this.loadMoreMessages();
                },
                error: () => {
                    this.toast.error('Failed to fetch session');
                    void this.router.navigate(['/sessions']);
                },
            });

        // Load warning messages
        this.graphSessionService
            .getSessionWarnings(this.sessionId)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (response) => {
                    const messages = response?.messages;
                    this.warningMessages = Array.isArray(messages) ? messages : null;
                    this.cdr.markForCheck();
                },
                error: (err) => {
                    console.error('Failed to load warnings:', err);
                    this.warningMessages = null;
                },
            });

        this.flowService
            .getGraphById(graphId)
            .pipe(
                takeUntil(this.destroy$),
                exhaustMap((rootGraph) =>
                    this.flowService.getGraphsLight().pipe(map((graphsLight) => ({ rootGraph, graphsLight })))
                )
            )
            .subscribe({
                next: ({ rootGraph, graphsLight }) => {
                    this.graphNameById = new Map(graphsLight.map((graph) => [graph.id, graph.name]));
                    this.graphNameById.set(rootGraph.id, rootGraph.name);
                    this.rebuildMessageState(this.messages);
                    this.isLoading = false;
                    this.cdr.markForCheck();
                },
                error: (err) => {
                    console.error('Failed to load data:', err);
                    this.isLoading = false;
                    this.cdr.markForCheck();
                },
            });
    }

    /** The flow a subgraph start or dispatch message ran, by the id the message carries; null when it is not loaded. */
    public getSubgraphName(message: GraphMessage): string | null {
        if (
            !isMessageType(message, MessageType.SUBGRAPH_START) &&
            !isMessageType(message, MessageType.SUBGRAPH_DISPATCH)
        )
            return null;
        const { subgraph_id: subgraphId } = message.message_data as
            | StartSubflowMessageData
            | DispatchSubflowMessageData;
        if (subgraphId == null) return null;
        return this.graphNameById.get(subgraphId) ?? null;
    }

    // Stop session only after message with type 'graph_end'
    private checkIfFinish() {
        const messages = this.sseService.messages();
        if (messages.length > 0) {
            const lastMessage: GraphMessage = messages[messages.length - 1];
            const lastTime = lastMessage.created_at;
            const sameTimeMessages = messages.filter((msg) => msg.created_at === lastTime);

            // Check for graph_end message - marks the session as finished
            if (sameTimeMessages.some((msg) => msg.message_data.message_type === MessageType.GRAPH_END)) {
                if (this.isFinishing) return;
                this.isFinishing = true;
                // graph_end authoritatively ends the session — flip the badge immediately.
                // The SSE service will block any late status: run from overwriting it.
                this.sseService.setStatus(GraphSessionStatus.ENDED);
                // Short drain — keep the stream open to catch any late messages,
                // then stop it and refine the final status once (ENDED/ERROR/STOP/...).
                this.finishTimer = setTimeout(() => {
                    this.finishTimer = null;
                    this.sseService.stopStream();
                    this.updateSessionStatus();
                }, this.DRAIN_DELAY_MS);
                return;
            }
        }
    }

    private updateSessionStatus(): void {
        const currentSessionId = this.sessionId;
        this.graphSessionService
            .getSessionUpdates(this.sessionId!)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: ({ status }: SessionUpdates) => {
                    if (this.sessionId !== currentSessionId) return;
                    // Refine the final status. The lock in the SSE service allows
                    // transitions between terminal statuses (ENDED → ERROR/STOP)
                    // but blocks downgrades back to run.
                    this.sseService.setStatus(status);
                },
                error: (err) => console.error(err),
            });
    }

    /** Reads the session's status every few seconds until it stops waiting for approval. */
    private startWaitingPoll(): void {
        if (this.waitingPoll || !this.sessionId) return;
        const sessionId = this.sessionId;
        this.waitingPoll = interval(WAITING_POLL_INTERVAL_MS)
            .pipe(
                // A failed read is retried on the next tick.
                exhaustMap(() =>
                    forkJoin({
                        session: this.graphSessionService.getSessionById(+sessionId),
                        messagesPage: this.graphSessionService.getSessionMessages(+sessionId, 1, 0),
                    }).pipe(catchError(() => EMPTY))
                ),
                takeUntil(this.destroy$)
            )
            .subscribe(({ session, messagesPage }) => {
                if (this.sessionId !== sessionId) return;
                if (session.status !== GraphSessionStatus.WAITING_FOR_USER) {
                    this.stopWaitingPoll();
                    this.onWaitingEnded(session.status);
                    return;
                }
                // A decision resumed the run and it paused again between two ticks: read the new request.
                if (messagesPage.count > this.serverMessageCount) {
                    this.serverMessageCount = messagesPage.count;
                    this.reconcileMessagesFromServer();
                }
            });
    }

    private stopWaitingPoll(): void {
        this.waitingPoll?.unsubscribe();
        this.waitingPoll = null;
    }

    /**
     * A decision resumed the session (pending, then run): open a new live stream and read the messages written since
     * the old one closed. A stop or an error just ends the wait.
     */
    private onWaitingEnded(status: GraphSessionStatus): void {
        if (TERMINAL_STATUSES.has(status)) {
            this.sseService.setStatus(status);
            return;
        }
        this.sseEnabled = true;
        this.sseService.startStream(this.sessionId!);
        this.sseService.setStatus(status);
        this.reconcileMessagesFromServer();
        this.cdr.markForCheck();
    }

    /** The host stopped the session: end the wait now instead of on the next status read. */
    public markStopped(): void {
        this.sseService.setStatus(GraphSessionStatus.STOP);
    }

    /** The graph node a message came from. Rendered as the heading of a finish card. */
    public getNodeNameFromMessage(message: GraphMessage): string | null {
        return message?.name ?? null;
    }

    // Check if we should show transition between sessions
    public shouldShowTransition(currentMessage: GraphMessage, index: number): boolean {
        // Divider marks a live hand-off between nodes; once the run reaches a terminal
        // status there is nothing to hand off, so it is not drawn on a finished session.
        if (TERMINAL_STATUSES.has(this.sseService.status())) return false;

        // Don't show transition for the first message
        if (index === 0) return false;

        const prevMessage = this.messages[index - 1];

        // If current message is 'start' and previous is 'finish', show transition
        return isMessageType(currentMessage, MessageType.START) && isMessageType(prevMessage, MessageType.FINISH);
    }

    public isIndideSubFlow(message: GraphMessage): boolean {
        return (
            isMessageType(message, MessageType.SUBGRAPH_START) || isMessageType(message, MessageType.SUBGRAPH_FINISH)
        );
    }

    public onViewNestedMessages(message: GraphMessage): void {
        if (!this.sseEnabled) {
            const subgraphExecutionId = (message.message_data as unknown as Record<string, unknown>)[
                'subgraph_execution_id'
            ] as string | undefined;
            if (subgraphExecutionId) {
                this.loadSubgraphMessages(subgraphExecutionId, 0);
            }
        }

        const context = this.getMessageContext(message);
        if (!context || !context.isGroupStart) return;
        const rootKey = this.getRootKeyForContext(context);
        if (!rootKey) return;
        const nextPath = [...context.path, context.key];
        const currentPath = this.drillPaths.get(rootKey);
        if (currentPath && this.pathsEqual(currentPath, nextPath)) {
            this.closingRootKeys.add(rootKey);
            this.cdr.markForCheck();
            setTimeout(() => {
                this.drillPaths.delete(rootKey);
                this.closingRootKeys.delete(rootKey);
                this.updateDrilldownView();
                this.cdr.markForCheck();
                // Drilldown removed → content height shrank. The container
                // doesn't fire a scroll event on shrink, so recompute manually.
                this.refreshScrollButtonsAfterRender();
            }, this.drilldownCloseDelayMs);
        } else {
            this.closingRootKeys.delete(rootKey);
            this.drillPaths.set(rootKey, nextPath);
        }
        this.updateDrilldownView();
        this.refreshScrollButtonsAfterRender();
    }

    public onBreadcrumbClick(rootKey: string, index: number): void {
        const currentPath = this.drillPaths.get(rootKey);
        if (!currentPath) return;
        this.drillPaths.set(rootKey, currentPath.slice(0, index + 1));
        this.updateDrilldownView();
        this.refreshScrollButtonsAfterRender();
    }

    private refreshScrollButtonsAfterRender(): void {
        requestAnimationFrame(() => {
            this.updateScrollButtonsVisibility();
            this.cdr.markForCheck();
        });
    }

    public isDrilldownRoot(message: GraphMessage): boolean {
        const context = this.getMessageContext(message);
        return !!context && context.isGroupStart && context.path.length === 0 && this.drillPaths.has(context.key);
    }

    public isDrilldownClosing(message: GraphMessage): boolean {
        const rootKey = this.getRootKeyForMessage(message);
        if (!rootKey) return false;
        return this.closingRootKeys.has(rootKey);
    }

    public hasNestedMessages(message: GraphMessage): boolean {
        const context = this.getMessageContext(message);
        if (!context) return false;
        return this.hasNestedMessagesForContext(context);
    }

    public isNestedMessagesOpen(message: GraphMessage): boolean {
        const context = this.getMessageContext(message);
        if (!context) return false;
        return this.isNestedMessagesOpenForContext(context);
    }

    private hasNestedMessagesForContext(context: MessageContext): boolean {
        return this.getNestedMessagesCountForContext(context) > 0;
    }

    private getNestedMessagesCountForContext(context: MessageContext): number {
        if (!context.isGroupStart) return 0;
        const backendCount = this.getBackendNestedMessagesCount(context);
        const liveCount = this.getLiveNestedMessagesCount(context);
        return Math.max(backendCount, liveCount);
    }

    private getBackendNestedMessagesCount(context: MessageContext): number {
        if (context.groupKind !== 'subgraph') return 0;
        const message = this.messages[context.index];
        const data = message?.message_data as StartSubflowMessageData | undefined;
        if (!data?.messages_count_by_subgraph || data.subgraph_id == null) return 0;
        const countsByType = data.messages_count_by_subgraph[data.subgraph_id];
        if (!countsByType) return 0;
        let sum = 0;
        for (const [type, count] of Object.entries(countsByType)) {
            if (RENDERABLE_MESSAGE_TYPES.has(type)) sum += count;
        }
        return sum;
    }

    private getLiveNestedMessagesCount(context: MessageContext): number {
        const nestedPath = [...context.path, context.key];
        return this.messageContexts.reduce(
            (count, ctx) =>
                this.pathStartsWith(ctx.path, nestedPath) && this.isRenderableNestedMessage(ctx) ? count + 1 : count,
            0
        );
    }

    // Mirrors the @switch cases in the nested drilldown template: only messages
    // whose type matches a case render as a card, so only those should be counted.
    private isRenderableNestedMessage(ctx: MessageContext): boolean {
        const type = this.messages[ctx.index]?.message_data?.message_type;
        switch (type) {
            case MessageType.START:
            case MessageType.PYTHON:
            case MessageType.LLM:
            case MessageType.EXTRACTED_CHUNKS:
            case MessageType.ERROR:
            case MessageType.CONDITION_GROUP:
            case MessageType.CLASSIFICATION_PROMPT:
            case MessageType.CONDITION_GROUP_MANIPULATION:
            case MessageType.FINISH:
            case MessageType.SUBGRAPH_START:
            case MessageType.SUBGRAPH_FINISH:
            case MessageType.SUBGRAPH_DISPATCH:
            case MessageType.FINDINGS:
            case MessageType.KEY_VALUE:
            case MessageType.APPROVAL_REQUESTED:
            case MessageType.APPROVAL_DECIDED:
                return true;
            default:
                return false;
        }
    }

    private isNestedMessagesOpenForContext(context: MessageContext): boolean {
        if (!context.isGroupStart) return false;
        const rootKey = this.getRootKeyForContext(context);
        if (!rootKey) return false;
        if (this.closingRootKeys.has(rootKey)) return false;
        const currentPath = this.drillPaths.get(rootKey);
        if (!currentPath) return false;
        const targetPath = [...context.path, context.key];
        return this.pathsEqual(currentPath, targetPath);
    }

    public getBreadcrumbs(message: GraphMessage): { key: string; label: string }[] {
        const rootKey = this.getRootKeyForMessage(message);
        if (!rootKey) return [];
        return this.breadcrumbsByRoot.get(rootKey) ?? [];
    }

    public getFilteredBreadcrumbs(message: GraphMessage): { key: string; label: string; index: number }[] {
        const rootKey = this.getRootKeyForMessage(message);
        if (!rootKey) return [];
        return this.filteredBreadcrumbsByRoot.get(rootKey) ?? [];
    }

    public onBreadcrumbSearch(rootKey: string, value: string): void {
        const nextValue = value ?? '';
        if (nextValue.trim().length === 0) {
            this.breadcrumbSearchByRoot.delete(rootKey);
        } else {
            this.breadcrumbSearchByRoot.set(rootKey, nextValue);
        }
        this.updateFilteredBreadcrumbs(rootKey);
        this.updateRootViews();
        this.cdr.markForCheck();
        this.scheduleBreadcrumbOverflowRefresh();
    }

    public getBreadcrumbSearchTerm(rootKey: string): string {
        return this.breadcrumbSearchByRoot.get(rootKey) ?? '';
    }

    public isBreadcrumbSearchExpanded(rootKey: string): boolean {
        return this.breadcrumbSearchExpandedByRoot.get(rootKey) ?? false;
    }

    public toggleBreadcrumbSearch(rootKey: string): void {
        const nextValue = !this.isBreadcrumbSearchExpanded(rootKey);
        if (nextValue) {
            this.breadcrumbSearchExpandedByRoot.set(rootKey, true);
        } else {
            this.breadcrumbSearchExpandedByRoot.delete(rootKey);
            this.breadcrumbSearchByRoot.delete(rootKey);
        }
        this.updateFilteredBreadcrumbs(rootKey);
        this.updateRootViews();
        this.cdr.markForCheck();
        this.scheduleBreadcrumbOverflowRefresh();
    }

    // Opening the search moves the focus into its field, which stays out of the Tab order while folded away.
    public onBreadcrumbSearchButton(rootKey: string, searchInput: HTMLInputElement): void {
        this.toggleBreadcrumbSearch(rootKey);
        if (this.isBreadcrumbSearchExpanded(rootKey)) {
            searchInput.focus();
        }
    }

    // Escape folds the search away and hands the focus back to its button.
    public closeBreadcrumbSearch(event: Event, rootKey: string, searchButton: HTMLButtonElement): void {
        event.stopPropagation();
        if (this.isBreadcrumbSearchExpanded(rootKey)) {
            this.toggleBreadcrumbSearch(rootKey);
        }
        searchButton.focus();
    }

    public onBreadcrumbSearchBlur(rootKey: string): void {
        if (!this.getBreadcrumbSearchTerm(rootKey).trim()) {
            this.breadcrumbSearchExpandedByRoot.delete(rootKey);
            this.breadcrumbSearchByRoot.delete(rootKey);
            this.updateFilteredBreadcrumbs(rootKey);
            this.updateRootViews();
            this.cdr.markForCheck();
            this.scheduleBreadcrumbOverflowRefresh();
        }
    }

    public scrollBreadcrumbs(container: HTMLElement, direction: 'left' | 'right'): void {
        if (!container) return;
        const baseOffset = Math.max(container.clientWidth * 0.6, 140);
        const offset = direction === 'left' ? -baseOffset : baseOffset;
        container.scrollBy({ left: offset, behavior: 'smooth' });
    }

    public onBreadcrumbsScroll(rootKey: string, container: HTMLElement): void {
        this.updateBreadcrumbOverflow(rootKey, container);
    }

    public hasBreadcrumbOverflow(rootKey: string): boolean {
        return this.breadcrumbOverflowByRoot.get(rootKey) ?? false;
    }

    public getDrilldownEntries(message: GraphMessage): MessageViewEntry[] {
        const rootKey = this.getRootKeyForMessage(message);
        if (!rootKey) return [];
        return this.drilldownEntriesByRoot.get(rootKey) ?? [];
    }

    public getRootKeyForMessage(message: GraphMessage): string | null {
        const context = this.getMessageContext(message);
        if (!context) return null;
        return this.getRootKeyForContext(context);
    }

    public getCurrentDrillEntry(message: GraphMessage): MessageViewEntry | null {
        const rootKey = this.getRootKeyForMessage(message);
        if (!rootKey) return null;
        return this.currentDrillEntryByRoot.get(rootKey) ?? null;
    }

    public getBreadcrumbLabel(key: string): string {
        const message = this.messageByKey.get(key);
        return message?.name ? runtimeNodeNameToLabel(message.name) : 'Subgraph';
    }

    private mergeMessages(incoming: GraphMessage[]): void {
        // Dedup must be per raw message (getDedupKey), not per identity/context key
        // (getMessageKey) — many stream events (task_start/tool_call/tool_result/task_finish)
        // share the same coarse node_stream identity key, so using it here would collapse
        // all but the first event of a node.
        // Never merge a message that belongs to another session. Guarded on
        // `session != null` so a payload without the field still merges normally.
        const currentSessionId = this.sessionId != null ? +this.sessionId : null;
        const toAdd = incoming.filter((m) => {
            if (currentSessionId !== null && m.session != null && +m.session !== currentSessionId) return false;
            const key = this.getDedupKey(m);
            if (this.seenKeys.has(key)) return false;
            this.seenKeys.add(key);
            return true;
        });
        if (toAdd.length === 0) return;
        this.messages = [...this.messages, ...toAdd].sort((a, b) => a.execution_order - b.execution_order);
    }

    private insertSubgraphMessages(subgraphExecutionId: string, incoming: GraphMessage[]): void {
        // See comment in mergeMessages: use the per-raw-message dedup key here too.
        const toAdd = incoming.filter((m) => {
            const key = this.getDedupKey(m);
            if (this.seenKeys.has(key)) return false;
            this.seenKeys.add(key);
            return true;
        });
        if (toAdd.length === 0) return;

        const finishIdx = this.messages.findIndex(
            (m) =>
                m.message_data.message_type === MessageType.SUBGRAPH_FINISH &&
                (m.message_data as unknown as Record<string, unknown>)['subgraph_execution_id'] === subgraphExecutionId
        );

        toAdd.sort((a, b) => a.execution_order - b.execution_order);

        if (finishIdx !== -1) {
            // Insert just before subgraph_finish — each new page accumulates at the bottom
            this.messages = [...this.messages.slice(0, finishIdx), ...toAdd, ...this.messages.slice(finishIdx)];
        } else {
            // subgraph_finish not yet loaded — fall back to inserting after subgraph_start
            const startIdx = this.messages.findIndex(
                (m) =>
                    m.message_data.message_type === MessageType.SUBGRAPH_START &&
                    (m.message_data as unknown as Record<string, unknown>)['subgraph_execution_id'] ===
                        subgraphExecutionId
            );
            if (startIdx === -1) return;
            this.messages = [...this.messages.slice(0, startIdx + 1), ...toAdd, ...this.messages.slice(startIdx + 1)];
        }
    }

    private loadSubgraphMessages(subgraphExecutionId: string, offset: number): void {
        if (this.loadingSubgraphIds.has(subgraphExecutionId) || !this.sessionId) return;
        this.loadingSubgraphIds.add(subgraphExecutionId);

        this.graphSessionService
            .getSessionMessages(+this.sessionId, this.PAGE_SIZE, offset, subgraphExecutionId)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (response) => {
                    this.insertSubgraphMessages(subgraphExecutionId, response.results);
                    this.subgraphOffsets.set(subgraphExecutionId, offset + this.PAGE_SIZE);
                    this.subgraphHasMore.set(subgraphExecutionId, response.next !== null);
                    this.loadingSubgraphIds.delete(subgraphExecutionId);
                    this.rebuildMessageState(this.messages);
                    this.cdr.markForCheck();
                },
                error: () => {
                    this.loadingSubgraphIds.delete(subgraphExecutionId);
                },
            });
    }

    private loadMoreSubgraphPage(subgraphExecutionId: string): void {
        const offset = this.subgraphOffsets.get(subgraphExecutionId) ?? 0;
        this.loadSubgraphMessages(subgraphExecutionId, offset);
    }

    public loadMoreMessages(): void {
        if (this.isLoadingMore || !this.hasMore || !this.sessionId) return;
        this.isLoadingMore = true;
        this.cdr.markForCheck();

        this.graphSessionService
            .getSessionMessages(+this.sessionId, this.PAGE_SIZE, this.currentOffset)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (response) => {
                    this.currentOffset += this.PAGE_SIZE;
                    this.serverMessageCount = response.count;
                    this.mergeMessages(response.results);
                    this.rebuildMessageState(this.messages);
                    this.hasMore = response.next !== null;
                    this.isLoadingMore = false;
                    this.cdr.markForCheck();
                    if (this.hasMore && this.isInsideOpenSubgraph()) {
                        this.loadMoreMessages();
                    }
                },
                error: () => {
                    this.isLoadingMore = false;
                    this.cdr.markForCheck();
                },
            });
    }

    // Bugfix (safe reconcile): once the run reaches a terminal status the backend has
    // persisted every message, so re-fetch the full list and merge it. mergeMessages() dedups
    // via seenKeys, so this only ADDS messages the realtime SSE stream missed (no duplicates).
    // Deliberately separate from loadMoreMessages() so it never touches the scroll-pagination
    // state and isn't affected by it.
    private reconcileMessagesFromServer(offset = 0): void {
        if (!this.sessionId) return;
        this.graphSessionService
            .getSessionMessages(+this.sessionId, this.PAGE_SIZE, offset)
            .pipe(takeUntil(this.destroy$))
            .subscribe({
                next: (response) => {
                    this.serverMessageCount = response.count;
                    this.mergeMessages(response.results);
                    this.rebuildMessageState(this.messages);
                    this.messagesChanged.emit(this.messages);
                    this.cdr.markForCheck();
                    if (response.next !== null) {
                        this.reconcileMessagesFromServer(offset + this.PAGE_SIZE);
                    }
                },
            });
    }

    private isInsideOpenSubgraph(): boolean {
        if (!this.messageContexts.length) return false;
        const last = this.messageContexts[this.messageContexts.length - 1];
        let postDepth = last.depth;
        if (last.isSubgraphStart) postDepth++;
        else if (last.isSubgraphFinish && postDepth > 0) postDepth--;
        return postDepth > 0;
    }

    private rebuildMessageState(messages: GraphMessage[]): void {
        this.buildMessageContexts(messages);
        this.syncDrillPaths(messages);
        this.updateDrilldownView();
    }

    private buildMessageContexts(messages: GraphMessage[]): void {
        this.messageContexts = [];
        this.messageContextByKey.clear();
        this.messageByKey.clear();

        const stack: string[] = [];
        let pendingGroup: { key: string; name: string; context: MessageContext; pushed: boolean } | null = null;

        messages.forEach((message, index) => {
            const key = this.getMessageKey(message);
            const isSubgraphStart = isMessageType(message, MessageType.SUBGRAPH_START);
            const isSubgraphFinish = isMessageType(message, MessageType.SUBGRAPH_FINISH);
            const isGenericStart = isMessageType(message, MessageType.START);
            const isGenericFinish = isMessageType(message, MessageType.FINISH);
            const messageType = message.message_data?.message_type;
            const isCdtStepType = !!messageType && CDT_STEP_MESSAGE_TYPES.has(messageType);

            if (pendingGroup && !pendingGroup.pushed && isCdtStepType) {
                pendingGroup.context.isGroupStart = true;
                pendingGroup.context.groupKind = 'cdt';
                stack.push(pendingGroup.key);
                pendingGroup.pushed = true;
            }

            let isCdtGroupFinish = false;
            if (
                pendingGroup?.pushed &&
                isGenericFinish &&
                message.name === pendingGroup.name &&
                stack.length > 0 &&
                stack[stack.length - 1] === pendingGroup.key
            ) {
                stack.pop();
                isCdtGroupFinish = true;
            }

            const path = [...stack];
            const context: MessageContext = {
                key,
                index,
                depth: stack.length,
                path,
                isGroupStart: isSubgraphStart,
                isGroupFinish: isSubgraphFinish || isCdtGroupFinish,
                groupKind: isSubgraphStart || isSubgraphFinish ? 'subgraph' : isCdtGroupFinish ? 'cdt' : null,
                isSubgraphStart,
                isSubgraphFinish,
            };

            this.messageContexts.push(context);
            this.messageContextByKey.set(key, context);
            this.messageByKey.set(key, message);

            if (isSubgraphStart) {
                stack.push(key);
            } else if (isSubgraphFinish && stack.length > 0) {
                stack.pop();
            }

            if (isGenericStart) {
                if (!pendingGroup || !pendingGroup.pushed) {
                    pendingGroup = { key, name: message.name, context, pushed: false };
                }
            } else if (isCdtGroupFinish) {
                pendingGroup = null;
            } else if (pendingGroup && !pendingGroup.pushed && isGenericFinish && message.name === pendingGroup.name) {
                pendingGroup = null;
            }
        });
    }

    private syncDrillPaths(messages: GraphMessage[]): void {
        if (this.drillPaths.size === 0) return;
        const keySet = new Set(messages.map((message) => this.getMessageKey(message)));
        [...this.drillPaths.entries()].forEach(([rootKey, path]) => {
            const isValid = path.every((key) => keySet.has(key));
            if (!isValid) {
                this.drillPaths.delete(rootKey);
                this.closingRootKeys.delete(rootKey);
                this.breadcrumbSearchByRoot.delete(rootKey);
                this.breadcrumbSearchExpandedByRoot.delete(rootKey);
                this.breadcrumbOverflowByRoot.delete(rootKey);
                this.filteredBreadcrumbsByRoot.delete(rootKey);
                this.drilldownEntriesByRoot.delete(rootKey);
                this.currentDrillEntryByRoot.delete(rootKey);
            }
        });
    }

    @HostListener('document:click', ['$event'])
    public onDocumentClick(event: MouseEvent): void {
        const target = event.target as HTMLElement | null;
        if (!target) return;
        if (target.closest('.breadcrumbs-search')) return;
        this.collapseEmptyBreadcrumbSearches();
    }

    @HostListener('window:resize')
    public onWindowResize(): void {
        this.scheduleBreadcrumbOverflowRefresh();
    }

    private collapseEmptyBreadcrumbSearches(): void {
        let didChange = false;
        this.breadcrumbSearchExpandedByRoot.forEach((isExpanded, rootKey) => {
            if (!isExpanded) return;
            const term = this.getBreadcrumbSearchTerm(rootKey).trim();
            if (!term) {
                this.breadcrumbSearchExpandedByRoot.delete(rootKey);
                this.breadcrumbSearchByRoot.delete(rootKey);
                didChange = true;
            }
        });
        if (didChange) {
            this.cdr.markForCheck();
            this.scheduleBreadcrumbOverflowRefresh();
        }
    }

    private updateDrilldownView(): void {
        this.updateVisibleMessages();
        this.updateDrilldownMessages();
        this.updateBreadcrumbs();
        this.updateRootViews();
    }

    private buildMessageEntry(message: GraphMessage, context?: MessageContext | null): MessageViewEntry {
        const resolvedContext = context ?? this.getMessageContext(message);
        const hasNestedMessages = resolvedContext ? this.hasNestedMessagesForContext(resolvedContext) : false;
        const nestedMessagesCount = resolvedContext ? this.getNestedMessagesCountForContext(resolvedContext) : 0;
        const isNestedMessagesOpen = resolvedContext ? this.isNestedMessagesOpenForContext(resolvedContext) : false;
        const index = resolvedContext ? resolvedContext.index : 0;
        const rootKey = resolvedContext ? this.getRootKeyForContext(resolvedContext) : null;
        return {
            key: this.getMessageKey(message),
            message,
            index,
            nodeName: this.getNodeNameFromMessage(message),
            subgraphName: this.getSubgraphName(message),
            hasNestedMessages,
            nestedMessagesCount,
            isNestedMessagesOpen,
            shouldShowTransition: this.shouldShowTransition(message, index),
            rootKey,
            rootView: null,
            nodeCompleted: this.isNodeStreamCompleted(message),
        };
    }

    // TaskNode/AgentNode stream events don't reliably carry `is_final: true` — the backend
    // contract is one `start`, 0..N stream events, then exactly one `finish` OR `error` message
    // (same `name`). Derive completion from the presence of that finish/error message in the
    // FULL message list, not the post-filter visible one. The backend stamps
    // a single execution_order per node run, shared by that run's stream and finish messages, so
    // equality means "same run". The `>=` comparison still keeps a later run's finish/error from
    // being matched against an earlier run's stream messages, since the later run's
    // execution_order is higher.
    private isNodeStreamCompleted(message: GraphMessage): boolean {
        const type = message.message_data?.message_type;
        if (!type || !STREAM_MESSAGE_TYPES.has(type)) return false;
        return this.messages.some((m) => {
            const data = m.message_data;
            return (
                !!data &&
                (data.message_type === MessageType.FINISH || data.message_type === MessageType.ERROR) &&
                m.name === message.name &&
                m.execution_order >= message.execution_order
            );
        });
    }

    private updateVisibleMessages(): void {
        // Build a set of message indices to show for stream message types
        // (task_node_stream, agent_node_stream): one card per node name+type — prefer final,
        // fall back to latest non-final.
        const streamShowIndex = new Map<string, number>(); // `${message_type}:${node_name}` -> message index to show

        for (const context of this.messageContexts) {
            if (context.path.length !== 0) continue;
            const msg = this.messages[context.index];
            const type = msg?.message_data?.message_type;
            if (!type || !STREAM_MESSAGE_TYPES.has(type)) continue;

            const isFinal = this.isStreamMessageFinal(msg.message_data);
            const groupKey = `${type}:${msg.name}`;
            const existing = streamShowIndex.get(groupKey);

            if (isFinal) {
                streamShowIndex.set(groupKey, context.index);
            } else if (existing === undefined) {
                streamShowIndex.set(groupKey, context.index);
            } else {
                const existingMsg = this.messages[existing];
                if (!this.isStreamMessageFinal(existingMsg?.message_data)) {
                    streamShowIndex.set(groupKey, context.index);
                }
            }
        }

        const streamShowSet = new Set(streamShowIndex.values());

        this.visibleMessageEntries = this.messageContexts
            .filter((context) => context.path.length === 0)
            .filter((context) => {
                const msg = this.messages[context.index];
                const data = msg?.message_data;
                const type = data?.message_type;
                if (!type || !RENDERABLE_MESSAGE_TYPES.has(type)) return false;
                if (!STREAM_MESSAGE_TYPES.has(type)) return true;
                return streamShowSet.has(context.index);
            })
            .map((context) => this.buildMessageEntry(this.messages[context.index], context));
    }

    private isStreamMessageFinal(data: MessageData | undefined): boolean {
        if (!data) return false;
        return (data as TaskNodeStreamMessageData | AgentNodeStreamMessageData).is_final === true;
    }

    private updateDrilldownMessages(): void {
        this.drilldownEntriesByRoot.clear();
        this.currentDrillEntryByRoot.clear();

        this.drillPaths.forEach((path, rootKey) => {
            const nestedEntries = this.messageContexts
                .filter((context) => this.pathsEqual(context.path, path) && this.isRenderableNestedMessage(context))
                .map((context) => this.buildMessageEntry(this.messages[context.index], context));
            this.drilldownEntriesByRoot.set(rootKey, nestedEntries);

            const currentKey = path.length === 0 ? rootKey : path[path.length - 1];
            const currentMessage = this.messageByKey.get(currentKey) ?? null;
            const currentContext = currentMessage ? (this.messageContextByKey.get(currentKey) ?? null) : null;
            this.currentDrillEntryByRoot.set(
                rootKey,
                currentMessage ? this.buildMessageEntry(currentMessage, currentContext) : null
            );
        });
    }

    private updateBreadcrumbs(): void {
        this.breadcrumbsByRoot.clear();
        this.filteredBreadcrumbsByRoot.clear();
        this.drillPaths.forEach((path, rootKey) => {
            this.breadcrumbsByRoot.set(
                rootKey,
                path.map((key) => ({
                    key,
                    label: this.getBreadcrumbLabel(key),
                }))
            );
            this.updateFilteredBreadcrumbs(rootKey);
        });
        this.scheduleBreadcrumbOverflowRefresh();
    }

    private updateRootViews(): void {
        if (this.visibleMessageEntries.length === 0) return;
        const rootViewsByKey = new Map<string, RootDrilldownView>();
        this.drillPaths.forEach((_path, rootKey) => {
            const groupKind = this.messageContextByKey.get(rootKey)?.groupKind ?? null;
            rootViewsByKey.set(rootKey, {
                rootKey,
                groupKind,
                isSubgraph: groupKind === 'subgraph',
                breadcrumbs: this.breadcrumbsByRoot.get(rootKey) ?? [],
                filteredBreadcrumbs: this.filteredBreadcrumbsByRoot.get(rootKey) ?? [],
                drilldownEntries: this.drilldownEntriesByRoot.get(rootKey) ?? [],
                currentDrillEntry: this.currentDrillEntryByRoot.get(rootKey) ?? null,
                breadcrumbSearchTerm: this.breadcrumbSearchByRoot.get(rootKey) ?? '',
                breadcrumbSearchExpanded: this.breadcrumbSearchExpandedByRoot.get(rootKey) ?? false,
                hasBreadcrumbOverflow: this.breadcrumbOverflowByRoot.get(rootKey) ?? false,
                isClosing: this.closingRootKeys.has(rootKey),
            });
        });

        this.visibleMessageEntries = this.visibleMessageEntries.map((entry) => {
            if (!entry.rootKey) {
                return entry.rootView ? { ...entry, rootView: null } : entry;
            }
            const isRootEntry = entry.rootKey === this.getMessageKey(entry.message);
            const rootView = isRootEntry ? (rootViewsByKey.get(entry.rootKey) ?? null) : null;
            if (entry.rootView === rootView) return entry;
            return { ...entry, rootView };
        });
    }

    private updateFilteredBreadcrumbs(rootKey: string): void {
        const breadcrumbs = this.breadcrumbsByRoot.get(rootKey) ?? [];
        const term = (this.breadcrumbSearchByRoot.get(rootKey) ?? '').trim().toLowerCase();
        const withIndex = breadcrumbs.map((crumb, index) => ({ ...crumb, index }));
        if (!term) {
            this.filteredBreadcrumbsByRoot.set(rootKey, withIndex);
            return;
        }
        this.filteredBreadcrumbsByRoot.set(
            rootKey,
            withIndex.filter((crumb) => crumb.label?.toLowerCase().includes(term))
        );
    }

    private updateBreadcrumbOverflow(rootKey: string, container: HTMLElement): void {
        const hasOverflow = container.scrollWidth > container.clientWidth + 1;
        if (this.breadcrumbOverflowByRoot.get(rootKey) === hasOverflow) return;
        this.breadcrumbOverflowByRoot.set(rootKey, hasOverflow);
        this.updateRootViews();
        this.cdr.markForCheck();
    }

    private scheduleBreadcrumbOverflowRefresh(): void {
        if (this.breadcrumbOverflowRefreshId !== null) return;
        this.breadcrumbOverflowRefreshId = window.setTimeout(() => {
            this.breadcrumbOverflowRefreshId = null;
            this.refreshBreadcrumbOverflow();
        }, 0);
    }

    private refreshBreadcrumbOverflow(): void {
        if (!this.breadcrumbScrollers) return;
        this.breadcrumbScrollers.forEach((scroller) => {
            const element = scroller.nativeElement;
            const rootKey = element.dataset['rootKey'];
            if (!rootKey) return;
            this.updateBreadcrumbOverflow(rootKey, element);
        });
    }

    private getMessageContext(message: GraphMessage): MessageContext | null {
        const key = this.getMessageKey(message);
        return this.messageContextByKey.get(key) || null;
    }

    private getMessageKey(message: GraphMessage): string {
        const type = message.message_data?.message_type;
        // Stable key for task_node_stream / agent_node_stream: one component per node name+type
        if (type === MessageType.TASK_NODE_STREAM || type === MessageType.AGENT_NODE_STREAM) {
            return `node_stream_${type}_${message.name}`;
        }
        return message.uuid ?? `${message.id}-${message.execution_order}-${message.created_at}`;
    }

    // Per-raw-message unique key used only for seenKeys dedup (see mergeMessages /
    // insertSubgraphMessages). Unlike getMessageKey, this never collapses distinct raw
    // messages onto a shared coarse key — every individual event must be kept.
    private getDedupKey(message: GraphMessage): string {
        return message.uuid ?? `${message.id}-${message.execution_order}-${message.created_at}`;
    }

    private getRootKeyForContext(context: MessageContext): string | null {
        if (context.path.length > 0) {
            return context.path[0];
        }

        return context.isGroupStart ? context.key : null;
    }

    private pathsEqual(left: string[], right: string[]): boolean {
        if (left.length !== right.length) return false;
        return left.every((value, index) => value === right[index]);
    }

    private pathStartsWith(path: string[], prefix: string[]): boolean {
        if (path.length < prefix.length) return false;
        return prefix.every((value, index) => value === path[index]);
    }
}
