import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    ButtonComponent,
    CustomInputComponent,
    DialogShellComponent,
    dialogShellConfig,
    largeDialogShellConfig,
    SelectComponent,
    SelectItem,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { notWhitespaceValidator } from '@shared/form-validators';
import {
    ActionCode,
    CatalogResponse,
    DeniedEntity,
    DuplicateRoleResponse,
    EntityPermissionChange,
    GetRoleResponse,
    ResourceCode,
    UpdateRoleRequest,
} from '@shared/models';
import {
    EntityRefusal,
    extractApiErrors,
    extractErrorCode,
    extractServerMessage,
    formatRefusal,
    readRefusal,
} from '@shared/utils';
import { distinctUntilChanged, EMPTY, filter, finalize, map, Observable, of, Subscription, switchMap, tap } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { RolesService } from '../../services/admin/roles.service';
import { RoleAccessDraft } from '../../services/role-access-draft';
import { RoleAccessRowsLoader, RoleAccessRowsSource } from '../../services/role-access-rows-loader';
import { defaultActionKeys, resourceOfEntityKind, roleAccessResources } from '../../utils/role-access.util';
import { CopyRoleDialogComponent, CopyRoleDialogData } from '../copy-role-dialog/copy-role-dialog.component';
import {
    PermissionExtensionFailure,
    PermissionExtensionRowsService,
} from '../permissions-table/permission-extension-rows.service';
import { permissionKey } from '../permissions-table/permission-matrix.util';
import { PermissionsTableComponent } from '../permissions-table/permissions-table.component';
import {
    RolePermissionsSaveSummaryDialogComponent,
    RolePermissionsSaveSummaryDialogData,
} from '../role-permissions-save-summary-dialog/role-permissions-save-summary-dialog.component';

export interface CreateRoleDialogData {
    /** Present in edit-mode; absent in create-mode. */
    role?: GetRoleResponse;
    /** Pre-selected target org when opening in create-mode from a row-level action. */
    preselectedOrgId?: number;
}

export type CreateRoleDialogResult = { action: 'created' | 'updated'; role: GetRoleResponse } | undefined;

type DialogMode = 'create' | 'edit';

/** A 400 field error of the role endpoints: `field` is the error's dotted `attr`. */
interface RoleFieldError {
    field: string;
    reason: string;
}

const ESCALATION_FALLBACK = "You can't grant permissions you don't have in that organization.";
const ROLE_NAME_CONFLICT = 'A role with this name already exists in the organization.';

@Component({
    selector: 'app-create-role-dialog',
    templateUrl: './create-role-dialog.component.html',
    styleUrls: ['./create-role-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        ButtonComponent,
        CdkScrollable,
        CustomInputComponent,
        DialogShellComponent,
        EnterSubmitDirective,
        PermissionsTableComponent,
        ReactiveFormsModule,
        SelectComponent,
        ValidationErrorsComponent,
    ],
    providers: [PermissionExtensionRowsService, RoleAccessDraft, RoleAccessRowsLoader],
})
export class CreateRoleDialogComponent implements OnInit {
    /** Takes the focus when the server refuses the name. */
    private readonly nameInput = viewChild.required<CustomInputComponent>('nameInput');

    private dialogRef = inject<DialogRef<CreateRoleDialogResult>>(DialogRef);
    private dialogData = inject<CreateRoleDialogData>(DIALOG_DATA, { optional: true });
    private permissionsService = inject(PermissionsService);
    private rolesService = inject(RolesService);
    private orgStorage = inject(OrganizationsStorageService);
    private toast = inject(ToastService);
    private dialog = inject(Dialog);
    private destroyRef = inject(DestroyRef);
    /** Rows extensions (e.g. plugins) add to the matrix; saved through them after the role itself. */
    protected readonly extensionRows = inject(PermissionExtensionRowsService);
    /** The one owner of the future permissions and of every rule on single items, as edited and as saved. */
    private readonly draft = inject(RoleAccessDraft);
    /** Loads the items of the role, or of the chosen organization while the role is created, into the draft. */
    protected readonly rowsLoader = inject(RoleAccessRowsLoader);

    /** Switches from create to edit once the role is created, so its rules on single items can be set. */
    readonly mode = signal<DialogMode>(this.dialogData?.role ? 'edit' : 'create');

    readonly isEditMode = computed(() => this.mode() === 'edit');

    /** The role being edited: the one passed in, or the one this dialog created. */
    private readonly editedRole = signal<GetRoleResponse | null>(this.dialogData?.role ?? null);

    /** In edit-mode fixed to the role's org; otherwise user-selectable. */
    readonly targetOrgId = signal<number | null>(
        this.dialogData?.role?.org_id ?? this.dialogData?.preselectedOrgId ?? null
    );

    readonly form = new FormGroup({
        name: new FormControl(this.dialogData?.role?.name ?? '', {
            nonNullable: true,
            validators: [
                notWhitespaceValidator(),
                Validators.required,
                Validators.minLength(3),
                Validators.maxLength(50),
            ],
        }),
        description: new FormControl<string | null>(this.dialogData?.role?.description ?? ''),
    });

    /** Whether the first rows and summaries of the items are loading; until they land the top cells are not known, so
     *  nothing can be ticked or saved. */
    readonly entityRowsLoading = signal(false);

    readonly catalog = computed<CatalogResponse | null>(() => this.permissionsService.catalog());

    /** Why the backend refused a row, by row code; shown under the row until the next submit. */
    readonly rowErrors = signal<ReadonlyMap<string, string>>(new Map());

    /** A refusal of the last save that is about no row of the table. */
    readonly saveRefusal = signal<string | null>(null);

    /** What the table shows as ticked: the future permissions and the extension cells together. */
    readonly matrixSelection = computed<ReadonlySet<string>>(() => {
        const catalog = this.catalog();
        return new Set([...(catalog ? defaultActionKeys(catalog, this.draft) : []), ...this.extensionRows.selected()]);
    });

    /** Options for the target-org picker (create-mode only). */
    readonly orgOptions = signal<SelectItem<number>[]>([]);

    readonly isSubmitting = signal(false);

    /** Why the last save of extension rows failed; shown above the matrix until the next submit. */
    readonly extensionError = signal<string | null>(null);

    /** The extension problem to show: a failed save, else rows that could not be loaded. */
    readonly extensionNotice = computed<string | null>(() => {
        const saveError = this.extensionError();
        if (saveError) return saveError;
        const loadFailures = this.extensionRows.loadFailures();
        return loadFailures.length > 0 ? loadFailures.map((failure) => failure.message).join(' ') : null;
    });

    /** One line when loading the target org's extension rows left ticked cells out (the actor can't grant them). */
    readonly leftOutNotice = computed<string | null>(() => {
        const leftOut = this.extensionRows.leftOut();
        if (leftOut.length === 0) return null;
        const counts = leftOut
            .map(({ groupLabel, count }) => `${count} ${groupLabel} permission${count === 1 ? '' : 's'}`)
            .join(', ');
        return `${counts} left out: you can't grant them in this organization.`;
    });

    private readonly formIsValid = toSignal(this.form.statusChanges.pipe(map(() => this.form.valid)), {
        initialValue: this.form.valid,
    });

    private readonly nameValue = toSignal(this.form.controls.name.valueChanges, {
        initialValue: this.form.controls.name.value,
    });

    /** What a required field lacks, said in the hover of the disabled Create/Save; empty when none is missing. */
    protected readonly missingFieldsHint = computed(() => {
        const organizationMissing = !this.isEditMode() && this.targetOrgId() === null;
        const nameMissing = this.nameValue().trim() === '';
        if (organizationMissing && nameMissing) return 'Choose an organization and enter a role name.';
        if (organizationMissing) return 'Choose an organization.';
        if (nameMissing) return 'Enter a role name.';
        return '';
    });

    readonly canSubmit = computed(() => {
        if (this.isSubmitting()) return false;
        if (!this.formIsValid()) return false;
        if (!this.isEditMode() && this.targetOrgId() === null) return false;
        // Saving before the extension rows land would drop what is ticked in them.
        if (this.extensionRows.isLoading()) return false;
        if (this.entityRowsLoading()) return false;
        return true;
    });

    /** Ceiling: the catalog cells the actor CANNOT grant in the currently-selected target org. */
    private readonly ungrantableCatalogCells = computed<{ resourceCode: string; action: ActionCode }[]>(() => {
        const catalog = this.catalog();
        const orgId = this.targetOrgId();
        if (!catalog || orgId === null || this.permissionsService.isSuperadmin) return [];
        return catalog.resource_types.flatMap((resourceType) =>
            resourceType.applicable_actions
                .filter((action) => !this.permissionsService.canInOrg(orgId, resourceType.code as ResourceCode, action))
                .map((action) => ({ resourceCode: resourceType.code, action }))
        );
    });

    private readonly catalogDisabledPermissions = computed<ReadonlySet<string>>(
        () =>
            new Set(
                this.ungrantableCatalogCells().map(({ resourceCode, action }) => permissionKey(resourceCode, action))
            )
    );

    /** Every cell that cannot be ticked: the catalog ceiling, and extension cells outside what the actor may grant
     *  (each extension says so for the target org). */
    readonly disabledPermissions = computed<ReadonlySet<string>>(
        () => new Set([...this.catalogDisabledPermissions(), ...this.extensionRows.disabledKeys()])
    );

    readonly dialogTitle = computed(() => {
        if (this.isEditMode()) {
            const orgName = this.editedRole()?.org?.name;
            return orgName ? `Edit role in ${orgName}` : 'Edit role';
        }
        return 'Create role';
    });

    readonly primaryButtonLabel = computed(() => (this.isEditMode() ? 'Save' : 'Create'));

    private readonly targetOrgChanges = toObservable(this.targetOrgId);

    /** What the dialog closes with, from Cancel and Esc too: a role saved before a failed retry is still reported. */
    protected readonly result = signal<CreateRoleDialogResult>(undefined);

    /** Whether "Role created" was already said (the dialog stays open on the role it created). */
    private createdAnnounced = false;

    /** The item rule changes of the last save as sent: an error names one by its position in this list. */
    private submittedItemChanges: readonly EntityPermissionChange[] = [];

    /** The load of the first items in flight; opening other items cancels it. */
    private itemsOpening = Subscription.EMPTY;

    ngOnInit(): void {
        const editedRole = this.editedRole();
        if (editedRole) {
            this.permissionsService
                .loadCatalog()
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe(() => this.startEditing(editedRole));
            this.extensionRows.loadForRole(editedRole.id);
            return;
        }
        // A new role lists the items of each organization chosen for it, until it is created.
        this.permissionsService
            .loadCatalog()
            .pipe(
                tap(() => this.startCreating()),
                switchMap(() => this.targetOrgChanges.pipe(distinctUntilChanged())),
                filter(() => !this.isEditMode()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((orgId) => this.openOrganizationItems(orgId));
        this.targetOrgChanges
            .pipe(distinctUntilChanged(), takeUntilDestroyed(this.destroyRef))
            .subscribe((orgId) => this.extensionRows.loadForOrg(orgId));
        this.loadCreatableOrgs();
    }

    /** Whether a Duplicate button should be shown in the header (edit-mode only, and only if the actor
     *  can create roles somewhere). */
    canDuplicate(): boolean {
        if (!this.isEditMode()) return false;
        if (this.permissionsService.isSuperadmin) return true;
        return this.permissionsService.orgsWith(ResourceCode.Roles, ActionCode.Create).length > 0;
    }

    onTargetOrgChanged(value: unknown): void {
        this.targetOrgId.set(typeof value === 'number' ? value : null);
        // If the newly-selected org lowers the ceiling, drop the future permissions the actor can't grant there.
        // (Extension rows are reloaded for the new org and prune their own cells when they land; its items are
        // listed instead of the old one's, whose edits are dropped.)
        for (const { resourceCode, action } of this.ungrantableCatalogCells()) {
            if (this.draft.defaultActions(resourceCode).has(action)) {
                this.draft.toggleDefault(resourceCode, action, false);
            }
        }
    }

    onSubmit(): void {
        if (!this.canSubmit()) {
            this.form.markAllAsTouched();
            return;
        }
        const name = this.form.controls.name.value.trim();
        const description = this.form.controls.description.value?.trim() || null;
        // Only what differs from the saved role is sent.
        const access = this.draft.payload();
        const editedRole = this.editedRole();
        this.submittedItemChanges = access.entity_permission_changes ?? [];

        this.isSubmitting.set(true);
        this.extensionError.set(null);
        this.rowErrors.set(new Map());
        this.saveRefusal.set(null);

        const roleSave$ = editedRole
            ? this.updateAfterSummary(editedRole.id, { name, description, ...access })
            : this.rolesService.createRole({
                  org_id: this.targetOrgId()!,
                  name,
                  description,
                  ...access,
                  permissions: access.permissions ?? [],
              });

        roleSave$
            .pipe(
                switchMap((role) => {
                    this.result.set({ action: this.result()?.action ?? (editedRole ? 'updated' : 'created'), role });
                    return this.extensionRows.save(role.id).pipe(map((failures) => ({ role, failures })));
                }),
                finalize(() => this.isSubmitting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: ({ role, failures }) => {
                    if (failures.length > 0) {
                        this.onExtensionSaveFailed(role, failures);
                        return;
                    }
                    if (!editedRole) {
                        this.onCreated(role);
                        return;
                    }
                    this.toast.success(this.successToast());
                    this.dialogRef.close(this.result());
                },
                error: (err: HttpErrorResponse) => this.handleError(err),
            });
    }

    /** Copies the saved role in the backend (with its rules on single items within the organization), then opens
     *  the editor on a copy made in the same organization. */
    onDuplicate(): void {
        const source = this.editedRole();
        if (!this.canDuplicate() || !source) return;
        this.dialog
            .open<DuplicateRoleResponse, CopyRoleDialogData>(
                CopyRoleDialogComponent,
                dialogShellConfig({ data: { source } })
            )
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((copy) => {
                if (!copy || copy.org_id !== source.org_id) return;
                this.dialog.open<CreateRoleDialogResult, CreateRoleDialogData>(
                    CreateRoleDialogComponent,
                    largeDialogShellConfig({ data: { role: copy } })
                );
            });
    }

    onCancel(): void {
        this.dialogRef.close(this.result());
    }

    private loadCreatableOrgs(): void {
        if (this.permissionsService.isSuperadmin) {
            this.orgStorage
                .getOrganizations()
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((orgs) => {
                    const opts = orgs.filter((o) => o.is_active).map((o) => ({ name: o.name, value: o.id }));
                    this.orgOptions.set(opts);
                    this.reconcileTargetOrg(opts);
                });
            return;
        }

        const creatable = this.permissionsService.orgsWith(ResourceCode.Roles, ActionCode.Create);
        const opts: SelectItem<number>[] = creatable.map((o) => ({ name: o.name, value: o.id }));
        this.orgOptions.set(opts);
        this.reconcileTargetOrg(opts);
    }

    /** Drops a preselected org that isn't in the creatable set; auto-picks the single option when nothing is
     *  selected. */
    private reconcileTargetOrg(opts: SelectItem<number>[]): void {
        const current = this.targetOrgId();
        if (current !== null && !opts.some((o) => o.value === current)) {
            this.targetOrgId.set(null);
        }
        if (this.targetOrgId() === null && opts.length === 1) {
            this.targetOrgId.set(opts[0].value);
        }
    }

    /** By what this dialog did to the role: created it (also when a retry finished the job) or updated it. */
    private successToast(): string {
        return this.result()?.action === 'created' && !this.createdAnnounced ? 'Role created' : 'Role updated';
    }

    /** Dry run first: a save that changes access shows its summary and waits for a confirm; Cancel saves nothing. */
    private updateAfterSummary(roleId: number, changes: UpdateRoleRequest): Observable<GetRoleResponse> {
        return this.rolesService.updateRole(roleId, changes, { dryRun: true }).pipe(
            switchMap((preview) => (preview.summary.length > 0 ? this.confirmSummary(preview.summary) : of(true))),
            switchMap((confirmed) => (confirmed ? this.rolesService.updateRole(roleId, changes) : EMPTY))
        );
    }

    private confirmSummary(lines: string[]): Observable<boolean> {
        return this.dialog
            .open<boolean, RolePermissionsSaveSummaryDialogData>(RolePermissionsSaveSummaryDialogComponent, {
                width: '480px',
                ariaLabel: 'Save changes to the role?',
                data: { lines },
            })
            .closed.pipe(map((confirmed) => confirmed === true));
    }

    /** The role is created: stay open on it, so its rules on single items can be set. */
    private onCreated(role: GetRoleResponse): void {
        this.toast.success('Role created');
        this.createdAnnounced = true;
        this.switchToEditing(role);
    }

    /** Edits the saved role from a clean slate: its saved settings, no pending changes, its items loaded again. */
    private switchToEditing(role: GetRoleResponse): void {
        this.editedRole.set(role);
        this.mode.set('edit');
        this.startEditing(role);
    }

    /** The draft starts from the role as saved, and the role's first rows and summaries are loaded into it. */
    private startEditing(role: GetRoleResponse): void {
        const catalog = this.catalog();
        if (!catalog) return;
        this.draft.load(roleAccessResources(catalog), role.permissions);
        this.openItems({ roleId: role.id, orgId: null });
    }

    /** A new role starts with no future permissions; the items come with the organization chosen for it. */
    private startCreating(): void {
        const catalog = this.catalog();
        if (catalog) this.draft.load(roleAccessResources(catalog), []);
    }

    /** Lists the items of the chosen organization (none while none is chosen), dropping the edits of the items listed
     *  before; the future permissions as edited stay. */
    private openOrganizationItems(orgId: number | null): void {
        this.draft.clearItems();
        this.openItems(orgId === null ? null : { orgId });
    }

    private openItems(source: RoleAccessRowsSource | null): void {
        this.itemsOpening.unsubscribe();
        this.entityRowsLoading.set(true);
        this.itemsOpening = this.rowsLoader
            .openRole(source)
            .pipe(
                finalize(() => this.entityRowsLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    /** The role is saved, its extension rows are not: stay open on the saved role so Save can try them again. */
    private onExtensionSaveFailed(role: GetRoleResponse, failures: PermissionExtensionFailure[]): void {
        const wasCreated = !this.isEditMode();
        this.switchToEditing(role);
        const groups = failures.map((failure) => failure.groupLabel).join(', ');
        const reasons = failures.map((failure) => failure.message).join(' ');
        this.extensionError.set(
            `${wasCreated ? 'The role was created' : 'The role was saved'}, but its ${groups} permissions were not. ` +
                `${reasons} Fix them and save again.`
        );
    }

    private handleError(err: HttpErrorResponse): void {
        const code = extractErrorCode(err);
        if (code === 'role_name_conflict') {
            this.showNameError(ROLE_NAME_CONFLICT);
            return;
        }
        if (code === 'permission_escalation_denied') {
            this.showEscalationRefusal(readRefusal(err));
            return;
        }
        // An error about a future permissions row or an item names it in its `attr`.
        const fieldErrors: RoleFieldError[] = extractApiErrors(err).flatMap(({ attr, detail }) =>
            attr === null ? [] : [{ field: attr, reason: detail }]
        );
        if (code === 'invalid' && fieldErrors.length) {
            this.showFieldErrors(fieldErrors);
            return;
        }
        this.toast.error(extractServerMessage(err) ?? 'Failed to save role');
    }

    /** Under Role Name, which takes the focus (and so scrolls into view). */
    private showNameError(reason: string): void {
        const name = this.form.controls.name;
        name.setErrors({ server: [reason] });
        name.markAsTouched();
        this.nameInput().inputEl.nativeElement.focus();
    }

    /** The refused items under their rows; a refusal about no item, or about items the admin can't see, on top. */
    private showEscalationRefusal(refusal: EntityRefusal): void {
        const denied = refusal.denied_entities;
        const byResource = new Map<string, DeniedEntity[]>();
        for (const entity of denied) {
            const resourceCode = resourceOfEntityKind(entity.entity_type);
            byResource.set(resourceCode, [...(byResource.get(resourceCode) ?? []), entity]);
        }
        this.rowErrors.set(
            new Map(
                Array.from(byResource, ([resourceCode, entities]) => [
                    resourceCode,
                    formatRefusal(
                        {
                            ...refusal,
                            denied_entities: entities,
                            has_hidden_denied_entities: false,
                            more_denied_count: 0,
                        },
                        ESCALATION_FALLBACK
                    ),
                ])
            )
        );
        if (denied.length === 0 || refusal.has_hidden_denied_entities || refusal.more_denied_count > 0) {
            this.saveRefusal.set(formatRefusal({ ...refusal, denied_entities: [] }, ESCALATION_FALLBACK));
        }
    }

    /** Name and description errors under their fields; future permissions and item errors under their rows. */
    private showFieldErrors(errors: RoleFieldError[]): void {
        const byResource = new Map<string, string[]>();
        const unplaced: string[] = [];
        for (const error of errors) {
            if (error.field === 'name') {
                this.showNameError(error.reason);
                continue;
            }
            const control = this.form.get(error.field);
            if (control) {
                control.setErrors({ server: [error.reason] });
                continue;
            }
            const placed = this.rowOfFieldError(error);
            if (!placed) {
                unplaced.push(error.reason);
                continue;
            }
            byResource.set(placed.resourceCode, [...(byResource.get(placed.resourceCode) ?? []), placed.text]);
        }
        this.rowErrors.set(new Map(Array.from(byResource, ([resourceCode, texts]) => [resourceCode, texts.join(' ')])));
        if (unplaced.length > 0) this.saveRefusal.set(unplaced.join(' '));
    }

    /**
     * The row an error is about, by its `attr`: `permissions.<resource type>` names the row;
     * `entity_permission_changes.<index>` names the item sent at that position, shown under its kind's row with its
     * name. Null for any other error (a whole field, a kind given everywhere), which goes on top.
     */
    private rowOfFieldError(error: RoleFieldError): { resourceCode: string; text: string } | null {
        const [field, key] = error.field.split('.');
        if (!key) return null;
        if (field === 'permissions') {
            return { resourceCode: key, text: error.reason };
        }
        if (field !== 'entity_permission_changes') return null;
        const change = this.submittedItemChanges[Number(key)];
        if (!change) return null;
        const name = this.draft.itemName(change.entity_kind, change.entity_id);
        return {
            resourceCode: resourceOfEntityKind(change.entity_kind),
            text: `${name ?? 'An item'}: ${error.reason}`,
        };
    }
}
