import { Clipboard, ClipboardModule } from '@angular/cdk/clipboard';
import { NgTemplateOutlet } from '@angular/common';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    input,
    signal,
    TemplateRef,
    untracked,
    viewChild,
} from '@angular/core';
import { FormGroup, ReactiveFormsModule } from '@angular/forms';
import {
    ColumnResizeDividerComponent,
    createColumnWidthState,
    CustomInputComponent,
    ExecutionTimeoutFieldComponent,
    ExecutionTimeoutFormField,
    HintMessageComponent,
    ValidationErrorsComponent,
    WebhookLegacyUrlComponent,
    WebhookLegacyUrlFocusTarget,
    WebhookTriggerSelectComponent,
} from '@shared/components';
import { ActionCode, ResourceCode, toSecretIds, WebhookTriggerModel } from '@shared/models';
import { ExecutionTimeoutLimitsStorageService, SecretsStorageService } from '@shared/services';
import { codeSuggestionKeyLabel, SECRET_CODE_NEEDS_USE_MESSAGE } from '@shared/utils';

import { PLATFORM_IS_MAC } from '../../../../core/services/platform-is-mac.token';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { CODE_DIFF_HINT_EXPAND_EDITOR } from '../../../core/constants/code-diff-hints';
import { WebhookTriggerNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { GetWebhookTriggerNodeRequest } from '../../../core/models/webhook-trigger';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { FlowService } from '../../../services/flow.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { codeChangeFor } from '../../../utils/diff';
import { describeTestRunBlocker, formatTestPayload } from '../../../utils/test-run';
import { CodeDiffViewComponent } from '../../code-diff-view/code-diff-view.component';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { MissingReferenceNoteComponent } from '../../missing-reference-note/missing-reference-note.component';
import { NodeSecretsFieldComponent } from '../../node-secrets-field/node-secrets-field.component';
import { PythonTerminalComponent } from '../python-node-panel/python-terminal/python-terminal.component';
import { webhookTriggerNameFormat } from '../shared/diff/webhook-trigger-name-format';
import { PythonCodeTestRun } from '../shared/python-code-test-run/python-code-test-run';
import {
    PYTHON_CODE_RUNNING_MESSAGE,
    pythonCodeSignature,
    resolveStoredCodeState,
    SAVE_GRAPH_BEFORE_CODE_RUN_MESSAGE,
    SAVE_NODE_BEFORE_CODE_RUN_MESSAGE,
    SAVE_TO_RUN_LATEST_CODE_MESSAGE,
    STORED_GRAPH_OUTDATED_MESSAGE,
    StoredCodeState,
} from '../shared/python-code-test-run/stored-python-code';
import { RunTestPayloadButtonComponent } from '../shared/run-test-payload-button/run-test-payload-button.component';
import { StorageGrantsFieldComponent } from '../shared/storage-grants-field/storage-grants-field.component';
import { TestPayloadSectionComponent } from '../shared/test-payload-section/test-payload-section.component';
import { TriggerTestPayloadState, withTestPayload } from '../shared/test-payload-section/trigger-test-payload.state';

/** The editor shown in the big right-hand pane of the expanded panel; the other one moves to the left column. */
type WebhookExpandedPane = 'code' | 'payload';

export const RUN_PYTHON_CODE_LABEL = 'Run python code';

@Component({
    selector: 'app-webhook-trigger-node-panel',
    imports: [
        ReactiveFormsModule,
        CustomInputComponent,
        CodeEditorComponent,
        ClipboardModule,
        NodeSecretsFieldComponent,
        WebhookTriggerSelectComponent,
        ColumnResizeDividerComponent,
        ValidationErrorsComponent,
        TestPayloadSectionComponent,
        RunTestPayloadButtonComponent,
        PythonTerminalComponent,
        NgTemplateOutlet,
        ExecutionTimeoutFieldComponent,
        MissingReferenceNoteComponent,
        DiffFieldMarkComponent,
        CodeDiffViewComponent,
        HintMessageComponent,
        StorageGrantsFieldComponent,
        WebhookLegacyUrlComponent,
    ],
    templateUrl: 'webhook-trigger-node-panel.component.html',
    styleUrls: ['webhook-trigger-node-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WebhookTriggerNodePanelComponent extends BaseSidePanel<WebhookTriggerNodeModel> {
    private readonly clipboard = inject(Clipboard);
    private readonly secretsStorageService = inject(SecretsStorageService);
    private readonly permissionsService = inject(PermissionsService);
    private readonly sidePanelService = inject(SidePanelService);
    private readonly flowService = inject(FlowService);
    private readonly executionTimeoutLimits = inject(ExecutionTimeoutLimitsStorageService);
    private readonly panelDiff = inject(NODE_PANEL_DIFF);
    private readonly isMac = inject(PLATFORM_IS_MAC);

    public override readonly isExpanded = input<boolean>(false);
    public readonly graphId = input<number | null>(null);

    /** Rendered by the panel shell in its header. */
    public readonly headerActionsTemplate = viewChild<TemplateRef<unknown>>('headerActionsTpl');
    private readonly triggerSelect = viewChild(WebhookTriggerSelectComponent);
    private readonly copyUrlButton = viewChild<ElementRef<HTMLButtonElement>>('copyUrlButton');

    public readonly isFormCollapsed = signal<boolean>(false);
    protected readonly expandedPane = signal<WebhookExpandedPane>('code');
    /**
     * Changes tab of a version preview, widened panel: the changed code, shown as a diff while the big pane holds
     * the code. A small code card gets the field mark instead.
     */
    protected readonly codeDiff = computed(() =>
        this.isExpanded() ? codeChangeFor(this.panelDiff(), 'python_code.code') : null
    );
    protected readonly codeDiffHint = CODE_DIFF_HINT_EXPAND_EDITOR;
    /** The triggers the select listed name a changed trigger in the mark's tooltip; one not listed: `trigger #id`. */
    // Reads `triggerSelect` while the fields are set up, so that query must stay declared above this field.
    protected readonly triggerNameFormat = webhookTriggerNameFormat(this.triggerSelect);
    /** Set by the first run: the terminal then stays under the code (it has its own hide toggle). */
    private readonly isCodeTerminalShown = signal(false);
    /** Height in px of an editor shown as a card (small panel, or the left column of the expanded one). */
    protected readonly smallEditorHeight = 220;
    protected readonly testPayload = new TriggerTestPayloadState(
        'webhook-trigger',
        computed(() => this.node().id)
    );
    protected readonly leftColumnWidth = createColumnWidthState('webhook-trigger-node', 406);
    /** "Run python code": the stored code run alone with the test payload, shown in a terminal under the code. */
    protected readonly codeTestRun = new PythonCodeTestRun();
    /**
     * Running this node, as a test run ("Run with test payload", which saves the flow and starts a session) or
     * its stored code alone ("Run python code"), needs Flows:Update and Flows:Use, outside a preview.
     */
    protected readonly canRunNode = this.flowReadOnly.canEditTriggerNodes;
    protected readonly showCodeTerminal = computed(
        () => this.isCodeTerminalShown() && this.canRunNode() && this.isExpanded()
    );
    /**
     * Only in the expanded panel, where the output terminal has room. Hidden without Flows:Update or
     * Flows:Use, and in a version preview.
     */
    protected readonly runPythonCodeIcon = computed(() =>
        this.canRunNode() && this.isExpanded() ? 'play-outline' : null
    );
    protected readonly runPythonCodeLabel = RUN_PYTHON_CODE_LABEL;
    /**
     * The node as the backend has stored it: its code and storage flag are what run-python-code executes;
     * null until the node is in the saved graph (new, pasted, or deleted and restored).
     */
    private readonly savedNode = computed<GetWebhookTriggerNodeRequest | null>(() =>
        this.flowService.savedWebhookTriggerNode(this.node().backendId)
    );
    private readonly storedCodeState = computed<StoredCodeState>(() =>
        resolveStoredCodeState(this.flowService.hasSavedGraph(), this.node().backendId, this.savedNode(), (savedNode) =>
            this.differsFromSaved(savedNode)
        )
    );
    /** Why "Run python code" cannot run now, or null. It runs the code saved on the backend, not the editor's. */
    protected readonly runCodeBlocker = computed<string | null>(() => {
        if (this.codeTestRun.isRunning()) return PYTHON_CODE_RUNNING_MESSAGE;
        switch (this.storedCodeState()) {
            case 'outdated':
                return STORED_GRAPH_OUTDATED_MESSAGE;
            case 'not-created':
                return SAVE_NODE_BEFORE_CODE_RUN_MESSAGE;
            case 'missing':
                return SAVE_GRAPH_BEFORE_CODE_RUN_MESSAGE;
            case 'changed':
                return SAVE_TO_RUN_LATEST_CODE_MESSAGE;
            case 'stored':
                // Only the payload: the lock while a flow run starts does not concern a code-only run.
                return describeTestRunBlocker(this.testPayload.check(), false);
        }
    });
    /** This node is being saved to the backend by the shell's Save (`onSaveClick`). */
    public readonly isSaving = computed(() => this.sidePanelService.savingNodeId() === this.node().id);
    /**
     * The node must be saved before its code can run although the panel may have no edit (e.g. a new node):
     * the panel shell then shows its Save button too. Save cannot help a `missing` or `outdated` node.
     */
    public readonly needsSave = computed(() => {
        if (this.isReadOnly()) return false;
        const state = this.storedCodeState();
        return state === 'not-created' || state === 'changed';
    });

    protected readonly secretCodeLockedMessage = SECRET_CODE_NEEDS_USE_MESSAGE;
    pythonCode: string = '';
    initialPythonCode: string = '';
    codeEditorHasError: boolean = false;
    protected executionTimeout!: ExecutionTimeoutFormField;
    /** Changing the selection needs Secrets:Use and an editable flow (not a Viewer, not a version preview). */
    public readonly canEditSecrets = computed(
        () => !this.isReadOnly() && this.permissionsService.canEditSecrets(ResourceCode.Flows)
    );
    public readonly secretsTooltip = computed(() =>
        this.canEditSecrets()
            ? `Secrets this webhook's code can access at runtime — create and manage secrets under Settings → Secrets. Press ${codeSuggestionKeyLabel(this.isMac)} in the code editor to insert get_secret('name').`
            : this.isReadOnly()
              ? "Secrets assigned to this webhook's code."
              : "Secrets already assigned to this webhook's code. You don't have permission to change which secrets are selected."
    );
    /** The code reads secrets and the user lacks Secrets:Use: the code and storage flag (which edits the code) are locked, the rest is not. */
    protected readonly isSecretCodeLocked = computed(
        () => !this.isReadOnly() && this.flowReadOnly.isSecretCodeLocked(this.node().data.python_code.secret_ids ?? [])
    );
    protected readonly isCodeReadOnly = computed(() => this.isReadOnly() || this.isSecretCodeLocked());
    public readonly selectedSecretIds = signal<number[]>([]);
    public readonly secretNames = computed(() =>
        this.canEditSecrets()
            ? this.secretsStorageService.namesForIds(this.selectedSecretIds())
            : (this.node().data.python_code.secret_names ?? [])
    );

    copied = signal<boolean>(false);
    selectedTrigger = signal<WebhookTriggerModel | null>(null);
    fullUrl = computed<string | null>(() => this.selectedTrigger()?.live_url ?? null);
    webhookInvalid = computed<boolean>(() => {
        const t = this.selectedTrigger();
        return !!t && !t.live_url;
    });
    /**
     * Stopping the trigger's old URL changes the trigger: Webhooks:Update, and, as it decides whether this node gets
     * deliveries, a trigger node the user may change (Flows:Update and Flows:Use, outside a preview; the backend
     * requires Flows:Use for a trigger with nodes attached). A storage grant lock does not count: it concerns the
     * node's file access, not its trigger.
     */
    protected readonly canStopLegacyUrl = computed(
        () =>
            this.flowReadOnly.canEditTriggerNodes() &&
            this.permissionsService.can(ResourceCode.Webhooks, ActionCode.Update)
    );
    /** Takes the focus after a stop: the copy button of the trigger URL, else the trigger field. */
    protected readonly legacyUrlFocusTarget: WebhookLegacyUrlFocusTarget = {
        focus: () => {
            const copyButton = this.copyUrlButton();
            if (copyButton) copyButton.nativeElement.focus();
            else this.triggerSelect()?.focus();
        },
    };

    constructor() {
        super();
        // A save gives a new node its backend id (a single-node save or a graph save); that is not an edit, so
        // it must not make the panel dirty and bring the Save button back.
        effect(() => {
            const backendId = this.node().backendId;
            untracked(() => {
                if (!this.form || this.baselineNode().backendId === backendId) return;
                this.updateBaseline((baseline) => ({ ...baseline, backendId }));
            });
        });
    }

    onTriggerResolved(trigger: WebhookTriggerModel | null): void {
        this.selectedTrigger.set(trigger);
    }

    /** A stop answered after another trigger was picked is not shown: it would replace the new pick. */
    protected onLegacyUrlStopped(stopped: WebhookTriggerModel): void {
        if (stopped.id !== this.selectedTrigger()?.id) return;
        this.selectedTrigger.set(stopped);
    }

    // Fixed to the accent purple regardless of the node's own (green) identity color --
    // this panel's field highlights aren't meant to track the node's canvas color.
    get activeColor(): string {
        return 'var(--accent-color)';
    }

    onPythonCodeChange(code: string): void {
        this.pythonCode = code;
        this.notifyExternalChange();
    }

    onCodeErrorChange(hasError: boolean): void {
        this.codeEditorHasError = hasError;
    }

    onSecretsChange(values: number[]): void {
        this.selectedSecretIds.set(values);
        this.notifyExternalChange();
    }

    /** Runs the stored code alone, as a webhook delivery of the test payload would call it. */
    protected runPythonCode(): void {
        if (!this.canRunNode()) return;
        const payload = this.testPayload.check().payload;
        const backendId = this.node().backendId;
        if (this.runCodeBlocker() !== null || payload === null || backendId == null) return;
        this.isCodeTerminalShown.set(true);
        // The backend runs the code it stores for the node; the blocker ensures the panel's code matches it.
        this.codeTestRun.run(
            {
                target: { type: 'webhook_trigger_node', id: backendId },
                variables: { trigger_payload: payload },
            },
            this.executionTimeoutLimits.secondsToRun(this.savedNode()?.python_code.execution_timeout)
        );
    }

    protected onTestPayloadTextChange(text: string): void {
        this.testPayload.edit(text);
        this.notifyExternalChange();
    }

    /**
     * Puts `pane` in the big pane, expanding the panel first when it is small. The expand icon of the
     * pane already shown big passes the other pane, so it swaps them back (as in the task panel).
     */
    protected expandPane(pane: WebhookExpandedPane): void {
        this.expandedPane.set(pane);
        if (!this.isExpanded()) {
            this.sidePanelService.requestExpand();
        }
    }

    initializeForm(): FormGroup {
        this.executionTimeout = new ExecutionTimeoutFormField(
            this.node().data.python_code.execution_timeout,
            this.executionTimeoutLimits.limits()
        );
        const form = this.fb.group({
            node_name: [this.node().node_name, this.createNodeNameValidators()],
            webhook_trigger: [this.node().data.webhook_trigger ?? null],
            execution_timeout: this.executionTimeout.control,
            storage_grants: [this.node().storageGrants],
        });
        this.pythonCode = this.node().data.python_code.code || '';
        this.initialPythonCode = this.pythonCode;
        this.selectedSecretIds.set(this.node().data.python_code.secret_ids ?? []);
        this.testPayload.reset(formatTestPayload(this.node().data.test_payload ?? {}));
        // The panel is reused when another webhook node is selected: a run of the previous one stops, and
        // the terminal starts hidden and empty.
        this.codeTestRun.reset();
        this.isCodeTerminalShown.set(false);
        return form;
    }

    createUpdatedNode(): WebhookTriggerNodeModel {
        return {
            ...this.node(),
            node_name: this.form.value.node_name,
            input_map: {},
            output_variable_path: null,
            storageGrants: this.form.get('storage_grants')?.value ?? undefined,
            data: {
                ...this.node().data,
                webhook_trigger: this.form.value.webhook_trigger ?? null,
                python_code: {
                    // Keeps the stored fields the panel does not edit (global_kwargs).
                    ...this.node().data.python_code,
                    name: this.node().data.python_code.name || 'Python Code',
                    code: this.pythonCode,
                    entrypoint: this.node().data.python_code.entrypoint || 'main',
                    secret_ids: this.selectedSecretIds(),
                    secret_names: this.secretNames(),
                    execution_timeout: this.executionTimeout.value,
                },
                test_payload: this.testPayload.payloadToSave(this.node().data.test_payload),
            },
        };
    }

    /** An invalid test payload edit was left out of the saved node (on close, autosave or Ctrl+S), so say so. */
    protected override afterNodeSaved(): void {
        this.testPayload.reportInvalidEditNotSaved();
    }

    /**
     * On close / autosave the payload does not depend on the other fields: an edit of it is saved
     * alone, the rest stays unsaved.
     */
    protected override saveWhenFormInvalid(): WebhookTriggerNodeModel | null {
        const payload = this.testPayload.editToSaveAlone(this.baselineNode().data.test_payload);
        if (payload === null) return null;
        this.updateBaseline((baseline) => withTestPayload(baseline, payload));
        this.testPayload.reportSavedAlone(this.isDirty());
        return withTestPayload(this.node(), payload);
    }

    protected override hasUnsavedEditsOutsideNode(): boolean {
        return this.testPayload.hasUnsavedInvalidEdit();
    }

    /**
     * The shell's Save: saves this node to the backend now (as the Python node's Save does), so its code can
     * run. Like Ctrl+S it saves nothing while the form is invalid (the shell disables the button then) and
     * keeps every edit; an invalid test payload edit is left out and reported, as on close.
     */
    public onSaveClick(): void {
        if (this.isEditingBlocked() || this.isSaving() || !this.form) return;
        if (this.form.invalid) {
            this.form.markAllAsTouched();
            return;
        }
        const updatedNode = this.onSaveSilently();
        if (updatedNode) {
            this.sidePanelService.requestSaveNode(updatedNode);
        }
    }

    copyWebhookUrl(): void {
        const url = this.fullUrl();
        if (!url) return;

        this.clipboard.copy(url);
        this.copied.set(true);
    }

    /** The code, secrets or execution timeout in the panel are not the ones the backend has stored. */
    private differsFromSaved(savedNode: GetWebhookTriggerNodeRequest): boolean {
        this.dirtyCheckTick();
        if (!this.form) return true;
        const savedCode = savedNode.python_code;
        const saved = pythonCodeSignature(savedCode.code, toSecretIds(savedCode.secrets));
        return (
            saved !== pythonCodeSignature(this.pythonCode, this.selectedSecretIds()) ||
            this.executionTimeoutLimits.secondsToRun(savedCode.execution_timeout) !==
                this.executionTimeoutLimits.secondsToRun(this.executionTimeout.value)
        );
    }
}
