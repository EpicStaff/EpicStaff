import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectorRef, computed, DestroyRef, Directive, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    AbstractControl,
    AsyncValidatorFn,
    FormControl,
    FormGroup,
    ValidationErrors,
    Validators,
} from '@angular/forms';
import { SelectItem } from '@shared/components';
import { httpUrlValidator, notWhitespaceValidator } from '@shared/form-validators';
import { ActionCode, CreateMcpToolRequest, GetMcpToolRequest, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { extractHttpErrorMessage, hiddenSecretOf, lockHiddenSecret, trackPickedSecrets } from '@shared/utils';
import { Observable, of, timer } from 'rxjs';
import { catchError, finalize, map, switchMap } from 'rxjs/operators';

import { ToastService } from '../../../../services/notifications';
import { ToolSaveOutcome } from '../../models/tool-save-outcome.model';
import { McpToolsService } from '../../services/mcp-tools/mcp-tools.service';

/**
 * Form state, validation and saving of an MCP tool, shared by the Add/Edit MCP Tool dialog and the Agents page tool
 * pane. Subclasses add the layout (template) and what happens after a save.
 */
@Directive()
export abstract class McpToolEditorBase implements OnInit {
    /** Secret ids picked in this form: a picked secret in the recycle bin keeps its option. */
    private readonly pickedSecretIds = signal<number[]>([]);
    public readonly secretItems = computed<SelectItem[]>(() => [
        { name: 'No secret', value: null },
        ...this.secretsStorageService.selectItems(this.pickedSecretIds()),
    ]);
    /** The saved auth secret the user can't see, by name: the backend keeps it while sent back null. */
    public readonly hiddenAuthSecret = computed(() =>
        hiddenSecretOf(this.selectedTool?.auth_secret_id, this.selectedTool?.reference_names?.auth_secret_id)
    );

    public readonly isSaving = signal<boolean>(false);
    protected readonly initialSnapshot = signal('');
    /** Bumped on every form value change, so `isDirty` re-reads the non-signal form state. */
    private readonly formChangeTick = signal(0);
    /** Whether anything differs from the loaded tool. */
    public readonly isDirty = computed(() => {
        this.formChangeTick();
        return !!this.form && this.snapshot() !== this.initialSnapshot();
    });

    form!: FormGroup;
    public selectedTool?: GetMcpToolRequest;
    public isEditMode: boolean = false;
    public backendErrorMessage: string | null = null;
    protected readonly destroyRef = inject(DestroyRef);
    protected readonly cdr = inject(ChangeDetectorRef);
    protected readonly mcpToolsService = inject(McpToolsService);
    protected readonly toastService = inject(ToastService);
    private readonly secretsStorageService = inject(SecretsStorageService);

    constructor() {
        const tool = this.initialTool();
        if (tool) {
            this.selectedTool = tool;
            this.isEditMode = true;
        }
    }

    ngOnInit(): void {
        this.initializeForm();
        this.initialSnapshot.set(this.snapshot());
        this.form.valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.formChangeTick.update((tick) => tick + 1));
        this.secretsStorageService
            .getSecrets()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                error: () => this.toastService.error('Failed to load secrets.'),
            });
    }

    private uniqueNameValidator(): AsyncValidatorFn {
        return (control: AbstractControl): Observable<ValidationErrors | null> => {
            const name = typeof control.value === 'string' ? control.value.trim() : '';
            if (!name) {
                return of(null);
            }

            // If in edit mode and name hasn't changed, skip validation
            if (this.isEditMode && name === this.selectedTool?.name) {
                return of(null);
            }

            // Debounce for 500ms before making the API call
            return timer(500).pipe(
                switchMap(() =>
                    this.mcpToolsService.getMcpTools({ name }).pipe(
                        map((tools) => {
                            const nameExists = tools.some((tool) => tool.name === name);
                            return nameExists ? { uniqueName: true } : null;
                        }),
                        catchError(() => of(null))
                    )
                )
            );
        };
    }

    private initializeForm(): void {
        this.form = new FormGroup({
            name: new FormControl(
                this.selectedTool?.name || '',
                [Validators.required, Validators.minLength(1), Validators.maxLength(255), notWhitespaceValidator()],
                [this.uniqueNameValidator()]
            ),
            transport: new FormControl(this.selectedTool?.transport || '', [
                Validators.required,
                Validators.maxLength(2048),
                httpUrlValidator(),
            ]),
            tool_name: new FormControl(this.selectedTool?.tool_name || '', [
                Validators.required,
                Validators.maxLength(255),
            ]),
            timeout: new FormControl(this.selectedTool?.timeout ?? 30, [
                Validators.required,
                Validators.min(1),
                Validators.max(1800),
            ]),
            auth_secret_id: new FormControl(this.selectedTool?.auth_secret_id ?? null),
            init_timeout: new FormControl(this.selectedTool?.init_timeout ?? 10, [
                Validators.required,
                Validators.min(1),
                Validators.max(120),
            ]),
        });
        lockHiddenSecret(this.form.controls['auth_secret_id'], this.hiddenAuthSecret());
        trackPickedSecrets(this.form, ['auth_secret_id'], this.pickedSecretIds, this.destroyRef);
    }

    public onSave(): void {
        if (this.form.invalid) {
            this.toastService.error('Please fill in all required fields correctly.');
            this.form.markAllAsTouched();
            this.cdr.markForCheck();
            return;
        }
        this.send(this.buildToolData(this.form.value.name.trim()));
    }

    /**
     * Saves the tool as `onSave()` does, without its toasts: for autosave. A new tool is created by its first such
     * save. `name` is sent in place of the form's (the caller keeps the stored name while the typed one is invalid or
     * taken; a new tool has none to keep, so it waits for a valid one). False, and nothing sent, when there is no name
     * yet or another field is invalid; the outcome of a save that was sent comes to `onSaveSettled`.
     */
    protected saveQuietly(name: string): boolean {
        if (this.isSaving() || !name) return false;
        const otherFieldInvalid = Object.entries(this.form.controls).some(
            ([key, control]) => key !== 'name' && control.invalid
        );
        if (otherFieldInvalid) return false;
        this.send(this.buildToolData(name));
        return true;
    }

    /** The form's state as compared for unsaved edits. */
    protected snapshot(): string {
        return JSON.stringify(this.form.getRawValue());
    }

    private buildToolData(name: string): CreateMcpToolRequest {
        const formValue = this.form.getRawValue();
        return {
            name,
            transport: formValue.transport.trim(),
            tool_name: formValue.tool_name.trim(),
            timeout: formValue.timeout ?? 30,
            // Only secrets the user may use are offered; a locked hidden one reads as null from getRawValue: null keeps it.
            auth_secret_id: formValue.auth_secret_id ?? null,
            init_timeout: formValue.init_timeout ?? 10,
        };
    }

    private send(toolData: CreateMcpToolRequest): void {
        // Clear previous backend error message
        this.backendErrorMessage = null;
        this.isSaving.set(true);
        const editing = this.isEditMode ? this.selectedTool : undefined;
        const request$ = editing
            ? this.mcpToolsService.updateMcpTool(editing.id, toolData)
            : this.mcpToolsService.createMcpTool(toolData);
        let outcome: ToolSaveOutcome | null = null;
        // Reported only once the save is over: the save queued behind this one starts from it.
        const settle = () => {
            this.isSaving.set(false);
            if (outcome) this.onSaveSettled(outcome);
        };
        request$.pipe(finalize(settle)).subscribe({
            next: (tool) => {
                if (!this.quietSaves) {
                    this.toastService.success(
                        editing
                            ? `MCP tool "${tool.name}" updated successfully!`
                            : `MCP tool "${tool.name}" created successfully!`
                    );
                }
                this.afterSaved(tool);
                outcome = 'saved';
            },
            error: (error: HttpErrorResponse) => {
                console.error(editing ? 'Error updating MCP tool:' : 'Error creating MCP tool:', error);
                this.backendErrorMessage = extractHttpErrorMessage(error);
                if (!this.quietSaves) this.toastService.error(this.backendErrorMessage);
                this.cdr.markForCheck();
                outcome = 'failed';
            },
        });
    }

    public getFieldError(fieldName: string): string | null {
        const field = this.form.get(fieldName);
        if (field?.invalid && (field?.dirty || field?.touched)) {
            if (field.errors?.['required']) {
                return 'This field is required';
            }
            if (field.errors?.['minlength']) {
                return `Minimum length is ${field.errors['minlength'].requiredLength}`;
            }
            if (field.errors?.['maxlength']) {
                return `Maximum length is ${field.errors['maxlength'].requiredLength}`;
            }
            if (field.errors?.['uniqueName']) {
                return 'A tool with this name already exists';
            }
        }
        return null;
    }

    /** The tool the editor opens with; null adds a new one. Called once, during construction: it may use `inject()`. */
    protected abstract initialTool(): GetMcpToolRequest | null;

    /** A create or update succeeded (its toast is shown already). */
    protected abstract afterSaved(tool: GetMcpToolRequest): void;

    /** Whether a save skips its toasts (autosave shows its own status instead). */
    protected readonly quietSaves: boolean = false;

    /** How a save ended. Nothing by default. */
    protected onSaveSettled(outcome: ToolSaveOutcome): void {
        void outcome;
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
