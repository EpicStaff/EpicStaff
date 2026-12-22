import {
    afterNextRender,
    Component,
    computed,
    ElementRef,
    inject,
    input,
    OnInit,
    output,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ReactiveFormsModule } from '@angular/forms';
import {
    AppSvgIconComponent,
    BinnedSecretNoteComponent,
    ErrorBannerComponent,
    HelpTooltipComponent,
    HintMessageComponent,
    SelectComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { ActionCode, GetMcpToolRequest, ResourceCode } from '@shared/models';
import { canOnEntity } from '@shared/utils';
import { merge } from 'rxjs';
import { filter } from 'rxjs/operators';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { McpToolEditorBase } from '../../../../../tools/components/mcp-tool-dialog/mcp-tool-editor.base';
import { ToolSaveOutcome } from '../../../../../tools/models/tool-save-outcome.model';
import { LabelsFieldComponent } from '../../../../components/labels/labels-field.component';
import { ExplorerToolsStore, toolKey } from '../../../../services/explorer-tools-store.service';
import { ToolAutosave } from '../../../../utils/tool-autosave';
import { DetailCrumb, DetailHeaderComponent } from '../detail-header/detail-header.component';
import { ToolSaveStatusComponent } from './tool-save-status.component';

/** The secret and the timeouts save after this pause; text fields save on blur. */
const CHANGE_DEBOUNCE_MS = 500;

/**
 * An MCP tool picked in the explorer, edited in place and saved as you go. Form state, validation and saving are the
 * MCP Tool dialog's (`McpToolEditorBase`).
 */
@Component({
    selector: 'app-mcp-tool-pane',
    host: { '(keydown)': 'onKeydown($event)' },
    imports: [
        ReactiveFormsModule,
        AppSvgIconComponent,
        BinnedSecretNoteComponent,
        DetailHeaderComponent,
        ErrorBannerComponent,
        HelpTooltipComponent,
        HintMessageComponent,
        SelectComponent,
        LabelsFieldComponent,
        ToolSaveStatusComponent,
        ValidationErrorsComponent,
    ],
    templateUrl: './mcp-tool-pane.component.html',
    styleUrls: ['./mcp-tool-pane.component.scss'],
})
export class McpToolPaneComponent extends McpToolEditorBase implements OnInit {
    readonly crumbs = input<DetailCrumb[]>([]);
    readonly showSidebar = input<boolean>(true);
    readonly toggleSidebar = output<void>();

    protected readonly settingsExpanded = signal<boolean>(true);

    /** The autosave's state and triggers; the header shows its status. */
    protected readonly autosave = new ToolAutosave(
        {
            readOnly: () => this.isReadOnly(),
            snapshot: () => this.snapshot(),
            savedSnapshot: () => this.initialSnapshot(),
            name: () => this.form.controls['name'],
            nameChanged: () => this.typedName() !== (this.selectedTool?.name ?? '').trim(),
            start: () => this.startAutosave(),
        },
        this.destroyRef
    );
    protected override readonly quietSaves = true;

    private readonly tools = inject(ExplorerToolsStore);
    /** The Labels field: the tool's labels in the tool label tree (`null` key while the tool is a draft). */
    protected readonly labelScope = this.tools.labels;
    protected readonly labelKey = computed<string | null>(() => {
        const tool = this.tools.selectedTool()?.tool.mcpTool;
        return tool ? toolKey('mcp', tool.id) : null;
    });
    private readonly permissions = inject(PermissionsService);
    /** Labels are part of the tool: changing them needs Edit on it. */
    protected readonly canEditLabels = computed(() =>
        canOnEntity(
            this.tools.selectedTool()?.tool.mcpTool ?? {},
            ActionCode.Update,
            this.permissions,
            ResourceCode.Tools
        )
    );
    /** The user may not save this tool (a new one needs Create on tools, an open one Edit on it), so no field can be edited. */
    protected readonly isReadOnly = computed(() =>
        this.tools.draftTool() ? !this.permissions.can(ResourceCode.Tools, ActionCode.Create) : !this.canEditLabels()
    );
    /** The labels a new tool gets once created (the label filters ticked when it was started). */
    protected readonly draftLabelIds = untracked(() => this.tools.draftTool()?.labelIds ?? []);
    /** What the save under way sends; stored as the saved state once it succeeds. */
    private sentSnapshot = '';
    /** The name was left while its uniqueness check was still running: save it once the check ends. */
    private nameAwaitsCheck = false;

    private readonly nameInput = viewChild<ElementRef<HTMLInputElement>>('nameInput');

    constructor() {
        super();
        // A new tool starts at its name.
        if (!this.isEditMode) afterNextRender(() => this.nameInput()?.nativeElement.focus());
        const unregister = this.tools.registerEditor({
            flush: () => this.autosave.flush(),
            hold: (held) => this.autosave.hold(held),
            hasUnsavedEdits: () => this.autosave.hasUnsavedEdits(),
        });
        this.destroyRef.onDestroy(unregister);
    }

    override ngOnInit(): void {
        super.ngOnInit();
        const controls = this.form.controls;
        merge(
            controls['timeout'].valueChanges,
            controls['init_timeout'].valueChanges,
            controls['auth_secret_id'].valueChanges
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.autosave.schedule(CHANGE_DEBOUNCE_MS));
        controls['name'].statusChanges
            .pipe(
                filter((status) => status !== 'PENDING' && this.nameAwaitsCheck),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => {
                this.nameAwaitsCheck = false;
                this.autosave.saveNow();
            });
    }

    protected onNameBlur(): void {
        this.nameAwaitsCheck = this.form.controls['name'].pending;
        this.autosave.saveNow();
    }

    /** Ctrl+S / Cmd+S saves at once. */
    protected onKeydown(event: KeyboardEvent): void {
        if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
            event.preventDefault();
            this.autosave.saveNow();
        }
    }

    protected initialTool(): GetMcpToolRequest | null {
        return untracked(() => inject(ExplorerToolsStore).selectedTool()?.tool.mcpTool ?? null);
    }

    /** A name that is empty, invalid, taken or still being checked is not sent: the stored one is, like agents do. */
    protected override snapshot(): string {
        return JSON.stringify({ ...this.form.getRawValue(), name: this.nameToSave() });
    }

    protected afterSaved(tool: GetMcpToolRequest): void {
        const created = !this.isEditMode;
        this.selectedTool = tool;
        this.isEditMode = true;
        this.initialSnapshot.set(this.sentSnapshot);
        if (created) this.tools.draftCreated('mcp', tool, this.draftLabelIds);
        else this.tools.toolSaved('mcp', tool);
    }

    protected override onSaveSettled(outcome: ToolSaveOutcome): void {
        this.autosave.settle(outcome);
    }

    private startAutosave(): boolean {
        this.sentSnapshot = this.snapshot();
        const started = this.saveQuietly(this.nameToSave());
        if (!started) this.form.markAllAsTouched();
        return started;
    }

    private nameToSave(): string {
        const name = this.form.controls['name'];
        const savedName = this.selectedTool?.name ?? '';
        return name.valid ? this.typedName() || savedName : savedName;
    }

    private typedName(): string {
        const typed: unknown = this.form.controls['name'].value;
        return typeof typed === 'string' ? typed.trim() : '';
    }
}
