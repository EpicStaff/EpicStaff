import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationDialogData, ConfirmationDialogService, ConfirmationResultWithOptions } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { GraphDto } from '../../../flows/models/graph.model';
import { FlowsApiService } from '../../../flows/services/flows-api.service';
import { ChatContractMissing } from '../../models/chat.model';
import { ChatContractFixComponent } from './chat-contract-fix.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const NOTHING_MISSING: ChatContractMissing = {
    missing_start_node: false,
    missing_end_node: false,
    start_variables: [],
    end_outputs: [],
};

/** A 409 as the backend sends it. */
function conflict(code: string, detail: string, context: Record<string, unknown>): HttpErrorResponse {
    return new HttpErrorResponse({
        status: 409,
        error: { type: 'client_error', errors: [{ code, detail, attr: null, context }] },
    });
}

/**
 * The flows API over one stored graph: bulk save applies node updates. It refuses a stale save_version with 409, then
 * a save while sessions wait for approval, unless the save asks to stop them.
 */
class FakeFlowsApi {
    graph = {} as GraphDto;
    waitingSessions = 0;
    // Another editor saving between Apply's fetch and its save.
    editBeforeNextSave = false;

    getGraphById(): Observable<GraphDto> {
        return of(structuredClone(this.graph));
    }

    bulkSaveGraph(_graphId: number, payload: Record<string, unknown>): Observable<GraphDto> {
        if (this.editBeforeNextSave) {
            this.editBeforeNextSave = false;
            this.graph.save_version += 1;
        }
        if (payload['save_version'] !== this.graph.save_version) {
            return throwError(() =>
                conflict(
                    'graph_version_conflict',
                    'Graph has been modified by another user. Please refresh and try again.',
                    { current_version: this.graph.save_version }
                )
            );
        }
        if (this.waitingSessions > 0 && payload['stop_waiting_sessions'] !== true) {
            return throwError(() =>
                conflict(
                    'waiting_sessions_exist',
                    'Sessions of this flow are waiting for approval. Continuing stops them.',
                    { count: this.waitingSessions }
                )
            );
        }
        this.waitingSessions = 0;
        for (const key of ['start_node_list', 'end_node_list'] as const) {
            for (const update of (payload[key] ?? []) as Record<string, unknown>[]) {
                const index = this.graph[key].findIndex((node) => node.id === update['id']);
                this.graph[key][index] = { ...this.graph[key][index], ...update };
            }
        }
        this.graph.save_version += 1;
        return of(structuredClone(this.graph));
    }
}

/** The confirmation dialog: keeps what it asked, and stays open until the test answers. */
class FakeConfirmationDialog {
    readonly questions: ConfirmationDialogData[] = [];
    private openDialog = new Subject<ConfirmationResultWithOptions | 'close'>();

    confirmWithOptions(options: ConfirmationDialogData): Observable<ConfirmationResultWithOptions | 'close'> {
        this.questions.push(options);
        this.openDialog = new Subject();
        return this.openDialog;
    }

    answer(confirmed: boolean): void {
        this.openDialog.next({ confirmed, checked: false });
        this.openDialog.complete();
    }
}

const CHAT_DOMAIN_VARIABLES = {
    chat_history: [],
    user_message: '',
    action: null,
    chat_extra_data: {},
    chat_user_id: null,
    chat_conversation_id: '',
    reply: '',
    actions: [],
    request_human: false,
};
const CHAT_OUTPUT_MAP = {
    reply: 'variables.reply',
    actions: 'variables.actions',
    request_human: 'variables.request_human',
};

describe('ChatContractFixComponent', () => {
    let fixture: ComponentFixture<ChatContractFixComponent>;
    let flowsApi: FakeFlowsApi;
    let confirmationDialog: FakeConfirmationDialog;
    let grantedFlowActions: ActionCode[];
    let appliedCount: number;
    const toast = { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() };

    async function render(missing: ChatContractMissing): Promise<void> {
        fixture = TestBed.createComponent(ChatContractFixComponent);
        fixture.componentRef.setInput('graphId', 7);
        fixture.componentRef.setInput('missing', missing);
        fixture.componentInstance.applied.subscribe(() => appliedCount++);
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    function applyButton(): HTMLButtonElement | null {
        const buttons = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('button'));
        return buttons.find((button) => /Apply to flow|Applying/.test(button.textContent ?? '')) ?? null;
    }

    async function clickApply(): Promise<void> {
        applyButton()!.click();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    async function answerDialog(confirmed: boolean): Promise<void> {
        confirmationDialog.answer(confirmed);
        await fixture.whenStable();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        appliedCount = 0;
        grantedFlowActions = [ActionCode.Read, ActionCode.Update];
        flowsApi = new FakeFlowsApi();
        confirmationDialog = new FakeConfirmationDialog();
        flowsApi.graph = {
            id: 7,
            save_version: 4,
            start_node_list: [
                {
                    id: 11,
                    graph: 7,
                    variables: {
                        variables: { context: 'ctx', user_message: 'hi' },
                        persistent_variables: { user: ['context'], organization: [] },
                    },
                    metadata: { position: { x: 0, y: 0 } },
                },
            ],
            end_node_list: [
                {
                    id: 12,
                    graph: 7,
                    output_map: { context: 'variables.context' },
                    metadata: { position: { x: 5, y: 0 } },
                },
            ],
        } as unknown as GraphDto;
        TestBed.configureTestingModule({
            imports: [ChatContractFixComponent],
            providers: [
                provideRouter([]),
                { provide: FlowsApiService, useValue: flowsApi },
                { provide: ToastService, useValue: toast },
                { provide: ConfirmationDialogService, useValue: confirmationDialog },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Flows && grantedFlowActions.includes(action),
                    },
                },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('adds the missing chat variables and outputs to the flow and keeps what it has', async () => {
        await render({ ...NOTHING_MISSING, start_variables: ['chat_history'], end_outputs: ['reply'] });
        await clickApply();

        expect(flowsApi.graph.start_node_list[0].variables).toEqual({
            variables: { ...CHAT_DOMAIN_VARIABLES, context: 'ctx', user_message: 'hi' },
            persistent_variables: { user: ['context'], organization: [] },
        });
        expect(flowsApi.graph.end_node_list[0].output_map).toEqual({
            ...CHAT_OUTPUT_MAP,
            context: 'variables.context',
        });
        expect(appliedCount).toBe(1);
    });

    it('saves nothing when the flow was fixed since the check, and still reports it applied', async () => {
        flowsApi.graph.start_node_list[0].variables = { variables: CHAT_DOMAIN_VARIABLES };
        flowsApi.graph.end_node_list[0].output_map = CHAT_OUTPUT_MAP;
        await render({ ...NOTHING_MISSING, end_outputs: ['reply'] });

        await clickApply();

        expect(flowsApi.graph.save_version).toBe(4);
        expect(appliedCount).toBe(1);
    });

    it('overwrites nothing and lets the user apply again when the flow changed meanwhile', async () => {
        await render({ ...NOTHING_MISSING, start_variables: ['chat_history'] });
        flowsApi.editBeforeNextSave = true;

        await clickApply();

        expect(appliedCount).toBe(0);
        expect(applyButton()!.disabled).toBe(false);
        expect(flowsApi.graph.start_node_list[0].variables['variables']).not.toHaveProperty('chat_history');
        expect(toast.warning).toHaveBeenCalledExactlyOnceWith('The flow changed meanwhile. Apply the fix again.');
        expect(confirmationDialog.questions).toHaveLength(0);
    });

    it('asks before stopping the sessions that wait for approval, then stops them and saves the fix', async () => {
        flowsApi.waitingSessions = 2;
        await render({ ...NOTHING_MISSING, start_variables: ['chat_history'] });

        await clickApply();

        expect(toast.warning).not.toHaveBeenCalled();
        expect(confirmationDialog.questions).toHaveLength(1);
        expect(confirmationDialog.questions[0].message).toContain('2');
        expect(flowsApi.waitingSessions).toBe(2);

        await answerDialog(true);

        expect(flowsApi.graph.start_node_list[0].variables['variables']).toHaveProperty('chat_history');
        expect(flowsApi.waitingSessions).toBe(0);
        expect(appliedCount).toBe(1);
    });

    it('changes nothing when the user keeps the waiting sessions, and asks again on the next apply', async () => {
        flowsApi.waitingSessions = 2;
        await render({ ...NOTHING_MISSING, start_variables: ['chat_history'] });

        await clickApply();
        expect(confirmationDialog.questions).toHaveLength(1);
        await answerDialog(false);

        expect(flowsApi.graph.start_node_list[0].variables['variables']).not.toHaveProperty('chat_history');
        expect(flowsApi.waitingSessions).toBe(2);
        expect(appliedCount).toBe(0);
        expect(applyButton()!.disabled).toBe(false);

        await clickApply();

        expect(confirmationDialog.questions).toHaveLength(2);
    });

    it('has no Apply without the right to edit flows', async () => {
        grantedFlowActions = [ActionCode.Read];
        await render({ ...NOTHING_MISSING, start_variables: ['chat_history'], end_outputs: ['reply'] });

        expect(applyButton()).toBeNull();
    });

    it('links to the flow editor instead of fixing a flow without an end node', async () => {
        await render({ ...NOTHING_MISSING, missing_end_node: true, start_variables: ['chat_history'] });

        expect(applyButton()).toBeNull();
        expect((fixture.nativeElement as HTMLElement).querySelector('a')?.getAttribute('href')).toBe('/flows/7');
    });
});
