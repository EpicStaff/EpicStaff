import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    ButtonComponent,
    CustomInputComponent,
    SelectComponent,
    SelectItem,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { notWhitespaceValidator } from '@shared/form-validators';
import {
    ActionCode,
    CatalogAction,
    CatalogResponse,
    DeniedEntitiesErrorBody,
    DeniedEntity,
    DuplicateRoleResponse,
    EntityKind,
    EntityPermissionChange,
    GetRoleResponse,
    RemoveActionsEverywhere,
    ResourceCode,
    RolePermission,
    UpdateRoleRequest,
} from '@shared/models';
import { formatDeniedEntitiesMessage, rolePermissionsToSet, setToRolePermissions } from '@shared/utils';
import { distinctUntilChanged, EMPTY, filter, finalize, map, Observable, of, switchMap } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { RoleEntityPermissionsApiService } from '../../services/admin/role-entity-permissions-api.service';
import { RolesService } from '../../services/admin/roles.service';
import {
    autoGrantOf,
    changesAfterRemovals,
    changesBeyondRemovedEverywhere,
    defaultActionsByResource,
    entityActionColumns,
    entityActionStates,
    FLAT_ENTITY_KINDS_OF_RESOURCE,
    itemsNarrowedEverywhere,
    loadRoleEntityRows,
    OrderedRuleChange,
    removableEverywhere,
    RemovalOrder,
    RemovedEverywhere,
    removedEverywhereOf,
    resourceOfEntityKind,
    RoleEntityRows,
} from '../../utils/role-entity-action-states.util';
import { CopyRoleDialogComponent, CopyRoleDialogData } from '../copy-role-dialog/copy-role-dialog.component';
import {
    PermissionExtensionFailure,
    PermissionExtensionRowsService,
} from '../permissions-table/permission-extension-rows.service';
import {
    PermissionMatrixGroup,
    PermissionMatrixRow,
    ResourceActionState,
} from '../permissions-table/permission-matrix.model';
import { catalogMatrixGroups, matrixRowKeys, permissionKey } from '../permissions-table/permission-matrix.util';
import { PermissionsTableComponent } from '../permissions-table/permissions-table.component';
import { RoleEntityPermissionsListComponent } from '../role-entity-permissions-list/role-entity-permissions-list.component';
import { RoleFileEntityPermissionsTreeComponent } from '../role-file-entity-permissions-tree/role-file-entity-permissions-tree.component';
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

/** One change of the role's rule on one item, as the per-item list and the files tree emit it. */
interface RuleChangeEvent {
    entityKind: EntityKind;
    entityId: number;
    actions: ActionCode[] | null;
    includeInside?: boolean;
}

/** A 400 field error of the role endpoints. */
interface RoleFieldError {
    field: string;
    value: unknown;
    reason: string;
}

const ESCALATION_FALLBACK = "You can't grant permissions you don't have in that organization.";

@Component({
    selector: 'app-create-role-dialog',
    templateUrl: './create-role-dialog.component.html',
    styleUrls: ['./create-role-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        ButtonComponent,
        CustomInputComponent,
        EnterSubmitDirective,
        PermissionsTableComponent,
        ReactiveFormsModule,
        RoleEntityPermissionsListComponent,
        RoleFileEntityPermissionsTreeComponent,
        SelectComponent,
        ValidationErrorsComponent,
    ],
    providers: [PermissionExtensionRowsService],
})
export class CreateRoleDialogComponent implements OnInit {
    private dialogRef = inject<DialogRef<CreateRoleDialogResult>>(DialogRef);
    private dialogData = inject<CreateRoleDialogData>(DIALOG_DATA, { optional: true });
    private permissionsService = inject(PermissionsService);
    private rolesService = inject(RolesService);
    private orgStorage = inject(OrganizationsStorageService);
    private toast = inject(ToastService);
    private dialog = inject(Dialog);
    private destroyRef = inject(DestroyRef);
    private readonly entityPermissionsApi = inject(RoleEntityPermissionsApiService);
    /** Rows extensions (e.g. plugins) add to the matrix; saved through them after the role itself. */
    protected readonly extensionRows = inject(PermissionExtensionRowsService);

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

    /** Ticked catalog permissions (the Default Actions); extension cells live in `extensionRows`. */
    readonly selectedPermissions = signal<Set<string>>(rolePermissionsToSet(this.dialogData?.role?.permissions ?? []));

    /** "Apply Default Actions to new {items}" as saved, by resource type; a type left out is on. */
    private readonly savedAutoGrant = signal<ReadonlyMap<string, boolean>>(autoGrantOf(this.dialogData?.role));

    /** "Apply Default Actions to new {items}" as the table shows it, by resource type; a type left out is on. */
    readonly autoGrantNewEntities = signal<ReadonlyMap<string, boolean>>(this.savedAutoGrant());

    /** What the role holds on the items, loaded once when the dialog edits a role. */
    private readonly entityRows = signal<RoleEntityRows>(new Map());

    /** Whether the role's items are loading; until they land nothing can be unticked or saved. */
    readonly entityRowsLoading = signal(false);

    /** Unsaved changes made on single items, by `<kind>:<id>`; the last change of an item wins. */
    private readonly entityChanges = signal<ReadonlyMap<string, OrderedRuleChange>>(new Map());

    /** Actions unticked for every item of a kind: the save takes them off every own rule, items not loaded included.
     *  Ticking the action again cancels it. */
    private readonly removals = signal<RemovalOrder>(new Map());

    private readonly removedEverywhere = computed<RemovedEverywhere>(() => removedEverywhereOf(this.removals()));

    /** The changes made on single items, without what was unticked everywhere after them; these are sent. */
    private readonly itemChanges = computed<EntityPermissionChange[]>(() =>
        changesAfterRemovals([...this.entityChanges().values()], this.removals())
    );

    /** What the list, the tree and the states show: the changes made on single items, and the loaded items the
     *  removals narrow. */
    readonly pendingEntityChanges = computed<EntityPermissionChange[]>(() => [
        ...this.itemChanges(),
        ...itemsNarrowedEverywhere(this.entityRows(), this.itemChanges(), this.removedEverywhere()),
    ]);

    readonly catalog = computed<CatalogResponse | null>(() => this.permissionsService.catalog());

    /** By cell key: whether all, some or none of the items of a type hold the action, unsaved changes included. */
    readonly resourceActionStates = computed<ReadonlyMap<string, ResourceActionState>>(() => {
        const catalog = this.catalog();
        if (!catalog) return new Map();
        return entityActionStates(
            catalog,
            this.entityRows(),
            this.pendingEntityChanges(),
            this.selectedPermissions(),
            this.removedEverywhere()
        );
    });

    /** Whether some items hold an action others lack: ticking it then leaves the narrower rules as they are. */
    readonly itemsNarrowDefaults = computed(() => [...this.resourceActionStates().values()].includes('some'));

    /** The role the per-item lists show; none before the role is created (they show a hint instead). */
    protected readonly entityRoleId = computed(() => (this.isEditMode() ? (this.editedRole()?.id ?? null) : null));

    protected readonly entityColumns = computed<ReadonlyMap<string, CatalogAction[]>>(() => {
        const catalog = this.catalog();
        return catalog ? entityActionColumns(catalog) : new Map();
    });

    protected readonly defaultActions = computed(() => defaultActionsByResource(this.selectedPermissions()));

    /** A built-in role's "Apply Default Actions to new {items}" cannot be changed. */
    protected readonly autoGrantLocked = computed(() => this.editedRole()?.is_built_in ?? false);

    /** Why the backend refused a row, by row code; shown under the row until the next submit. */
    readonly rowErrors = signal<ReadonlyMap<string, string>>(new Map());

    /** A refusal of the last save that is about no row of the table. */
    readonly saveRefusal = signal<string | null>(null);

    /** Every group of the matrix: the catalog's, then the extensions'. */
    private readonly matrixGroups = computed<PermissionMatrixGroup[]>(() => {
        const catalog = this.catalog();
        return [...(catalog ? catalogMatrixGroups(catalog) : []), ...this.extensionRows.groups()];
    });

    private readonly matrixRows = computed<PermissionMatrixRow[]>(() =>
        this.matrixGroups().flatMap((group) => group.rows)
    );

    /** What the table shows as ticked: catalog permissions and extension cells together. */
    readonly matrixSelection = computed<ReadonlySet<string>>(
        () => new Set([...this.selectedPermissions(), ...this.extensionRows.selected()])
    );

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

    readonly canSubmit = computed(() => {
        if (this.isSubmitting()) return false;
        if (!this.formIsValid()) return false;
        if (!this.isEditMode() && this.targetOrgId() === null) return false;
        // Saving before the extension rows land would drop what is ticked in them.
        if (this.extensionRows.isLoading()) return false;
        if (this.entityRowsLoading()) return false;
        return true;
    });

    /** Ceiling set: catalog keys the actor CANNOT grant in the currently-selected target org. */
    private readonly catalogDisabledPermissions = computed<Set<string>>(() => {
        const catalog = this.catalog();
        const orgId = this.targetOrgId();
        if (!catalog || orgId === null || this.permissionsService.isSuperadmin) {
            return new Set<string>();
        }
        const disabled = new Set<string>();
        for (const rt of catalog.resource_types) {
            for (const action of rt.applicable_actions) {
                if (!this.permissionsService.canInOrg(orgId, rt.code as ResourceCode, action)) {
                    disabled.add(`${rt.code}:${action}`);
                }
            }
        }
        return disabled;
    });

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

    protected readonly flatEntityKinds = FLAT_ENTITY_KINDS_OF_RESOURCE;
    protected readonly filesResource: string = ResourceCode.Files;

    private readonly targetOrgChanges = toObservable(this.targetOrgId);

    /** What the dialog reports on close once the role was saved at least once (also when it closes by Cancel). */
    private result: CreateRoleDialogResult = undefined;

    /** Whether "Role created" was already said (the dialog stays open on the role it created). */
    private createdAnnounced = false;

    /** Orders changes on single items and removals everywhere (see `RemovalOrder`). */
    private sequence = 0;
    ngOnInit(): void {
        // disableClose keeps a stray backdrop click from losing the form; Escape is asked for, so it cancels.
        // A dropdown that closed on this Escape has taken it.
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((event) => {
                event.preventDefault();
                this.onCancel();
            });

        this.permissionsService.loadCatalog().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();

        const editedRole = this.editedRole();
        if (editedRole) {
            this.extensionRows.loadForRole(editedRole.id);
            this.loadEntityRows(editedRole.id);
            return;
        }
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
        // If the newly-selected org lowers the ceiling, prune ungrantable keys from selection.
        // (Extension rows are reloaded for the new org and prune their own cells when they land.)
        this.selectedPermissions.update((set) => {
            const disabled = this.catalogDisabledPermissions();
            if (disabled.size === 0) return set;
            const next = new Set<string>();
            for (const k of set) if (!disabled.has(k)) next.add(k);
            return next;
        });
    }

    onPermissionToggle(event: { resourceType: string; action: ActionCode; select: boolean }): void {
        this.setCells([permissionKey(event.resourceType, event.action)], event.select);
    }

    onSelectAll(): void {
        if (!this.catalog()) return;
        const disabled = this.disabledPermissions();
        const grantable = matrixRowKeys(this.matrixRows()).filter((key) => !disabled.has(key));
        this.cancelRemovals(grantable);
        this.selectedPermissions.set(new Set(grantable.filter((key) => !this.extensionRows.owns(key))));
        this.extensionRows.replaceSelection(grantable.filter((key) => this.extensionRows.owns(key)));
    }

    onClearAll(): void {
        this.removeEverywhere(matrixRowKeys(this.matrixRows()));
        this.selectedPermissions.set(new Set());
        this.extensionRows.replaceSelection([]);
    }

    onResourceToggle(event: { resourceCode: string; select: boolean }): void {
        const row = this.matrixRows().find((candidate) => candidate.code === event.resourceCode);
        if (!row) return;
        this.setCells(matrixRowKeys([row]), event.select);
    }

    onGroupToggle(event: { groupKey: string; select: boolean }): void {
        this.setCells(matrixRowKeys(this.groupRows(event.groupKey)), event.select);
    }

    onGroupActionToggle(event: { groupKey: string; actionCode: ActionCode; select: boolean }): void {
        const keys = this.groupRows(event.groupKey)
            .filter((row) => row.actions.includes(event.actionCode))
            .map((row) => permissionKey(row.code, event.actionCode));
        this.setCells(keys, event.select);
    }

    onEnableRecommendedForResource(event: { resourceCode: string; keys: string[] }): void {
        this.setCells(event.keys, true);
    }

    onAutoGrantToggle(event: { resourceType: string; value: boolean }): void {
        this.autoGrantNewEntities.update((values) => new Map(values).set(event.resourceType, event.value));
    }

    /** Keeps the item's latest change; resetting an item without a saved own rule leaves nothing to send. */
    onRuleChange(event: RuleChangeEvent): void {
        const key = `${event.entityKind}:${event.entityId}`;
        const savedSource = this.entityRows()
            .get(event.entityKind)
            ?.find((row) => row.entity_id === event.entityId)?.source;
        this.entityChanges.update((changes) => {
            const next = new Map(changes);
            if (event.actions === null && !event.includeInside && savedSource && savedSource !== 'own') {
                next.delete(key);
                return next;
            }
            const change: EntityPermissionChange = {
                entity_kind: event.entityKind,
                entity_id: event.entityId,
                actions: event.actions,
                ...(event.includeInside ? { include_inside: true } : {}),
            };
            return next.set(key, { change, order: ++this.sequence });
        });
    }

    onSubmit(): void {
        if (!this.canSubmit()) {
            this.form.markAllAsTouched();
            return;
        }
        const name = this.form.controls.name.value.trim();
        const description = this.form.controls.description.value?.trim() || null;
        const permissions = this.permissionsPayload();
        const removed = this.removedEverywhere();
        // Only what changed on single items is sent, never the role's whole list of rules; a change that only does
        // what removing the actions everywhere does is left to that.
        const entityChanges = changesBeyondRemovedEverywhere(this.entityRows(), this.itemChanges(), removed);
        const changesPayload = entityChanges.length > 0 ? { entity_permission_changes: entityChanges } : {};
        const editedRole = this.editedRole();

        this.isSubmitting.set(true);
        this.extensionError.set(null);
        this.rowErrors.set(new Map());
        this.saveRefusal.set(null);

        const roleSave$ = editedRole
            ? this.updateAfterSummary(editedRole.id, {
                  name,
                  description,
                  permissions,
                  ...changesPayload,
                  ...(removed.size > 0 ? { remove_actions_everywhere: removedPayload(removed) } : {}),
              })
            : this.rolesService.createRole({
                  org_id: this.targetOrgId()!,
                  name,
                  description,
                  permissions,
                  ...changesPayload,
              });

        roleSave$
            .pipe(
                switchMap((role) => {
                    this.result = { action: this.result?.action ?? (editedRole ? 'updated' : 'created'), role };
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
                    this.dialogRef.close(this.result);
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
            .open<DuplicateRoleResponse, CopyRoleDialogData>(CopyRoleDialogComponent, {
                width: '480px',
                disableClose: true,
                data: { source },
            })
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((copy) => {
                if (!copy || copy.org_id !== source.org_id) return;
                this.dialog.open<CreateRoleDialogResult, CreateRoleDialogData>(CreateRoleDialogComponent, {
                    width: 'calc(100vw - 2rem)',
                    height: 'calc(100vh - 2rem)',
                    disableClose: true,
                    data: { role: copy },
                });
            });
    }

    onCancel(): void {
        this.dialogRef.close(this.result);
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
        return this.result?.action === 'created' && !this.createdAnnounced ? 'Role created' : 'Role updated';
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
        this.savedAutoGrant.set(autoGrantOf(role));
        this.autoGrantNewEntities.set(this.savedAutoGrant());
        this.entityChanges.set(new Map());
        this.removals.set(new Map());
        this.loadEntityRows(role.id);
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
        const code: string | undefined = err.error?.code;
        if (code === 'role_name_conflict') {
            this.toast.error('A role with this name already exists in the organization.');
            return;
        }
        if (code === 'permission_escalation_denied') {
            this.showEscalationRefusal(err.error);
            return;
        }
        if (code === 'invalid' && Array.isArray(err.error?.errors)) {
            this.showFieldErrors(err.error.errors);
            return;
        }
        this.toast.error(err.error?.message ?? 'Failed to save role');
    }

    /** The refused items under their rows; a refusal about no item, or about items the admin can't see, on top. */
    private showEscalationRefusal(body: Partial<DeniedEntitiesErrorBody> | null): void {
        const denied = Array.isArray(body?.denied_entities) ? body.denied_entities : [];
        const byResource = new Map<string, DeniedEntity[]>();
        for (const entity of denied) {
            const resourceCode = resourceOfEntityKind(entity.entity_type);
            byResource.set(resourceCode, [...(byResource.get(resourceCode) ?? []), entity]);
        }
        this.rowErrors.set(
            new Map(
                Array.from(byResource, ([resourceCode, entities]) => [
                    resourceCode,
                    formatDeniedEntitiesMessage(
                        { ...body, denied_entities: entities, hidden_denied_count: 0, more_denied_count: 0 },
                        ESCALATION_FALLBACK
                    ),
                ])
            )
        );
        if (denied.length === 0 || (body?.hidden_denied_count ?? 0) > 0 || (body?.more_denied_count ?? 0) > 0) {
            this.saveRefusal.set(formatDeniedEntitiesMessage({ ...body, denied_entities: [] }, ESCALATION_FALLBACK));
        }
    }

    /** Name and description errors under their fields; Default Actions, new-items and item errors under their rows. */
    private showFieldErrors(errors: RoleFieldError[]): void {
        const byResource = new Map<string, string[]>();
        const unplaced: string[] = [];
        for (const error of errors) {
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

    private rowOfFieldError(error: RoleFieldError): { resourceCode: string; text: string } | null {
        const value = error.value;
        if (typeof value !== 'object' || value === null) return null;
        if ('resource_type' in value && typeof value.resource_type === 'string') {
            return { resourceCode: value.resource_type, text: error.reason };
        }
        if ('entity_kind' in value && 'entity_id' in value) {
            const kind = value.entity_kind as EntityKind;
            const name = this.entityRows()
                .get(kind)
                ?.find((row) => row.entity_id === value.entity_id)?.name;
            return { resourceCode: resourceOfEntityKind(kind), text: `${name ?? 'An item'}: ${error.reason}` };
        }
        return null;
    }

    /** Ticks or clears cells. Ticking skips disabled cells and cancels unticking the actions everywhere; clearing
     *  reaches disabled cells too, since removing is always allowed (extension cells excepted: each extension judges
     *  its own), and takes the actions off every item. Extension cells go to their extension, the rest to the
     *  catalog. */
    private setCells(keys: readonly string[], select: boolean): void {
        if (select) this.cancelRemovals(keys);
        else this.removeEverywhere(keys);
        const disabled = this.disabledPermissions();
        const extensionKeys = keys.filter((key) => this.extensionRows.owns(key) && !disabled.has(key));
        const catalogKeys = keys.filter((key) => !this.extensionRows.owns(key) && (!select || !disabled.has(key)));
        if (extensionKeys.length > 0) this.extensionRows.setSelected(extensionKeys, select);
        if (catalogKeys.length === 0) return;
        this.selectedPermissions.update((set) => {
            const next = new Set(set);
            for (const key of catalogKeys) {
                if (select) next.add(key);
                else next.delete(key);
            }
            return next;
        });
    }

    /** Unticks the cells' actions for every item of their types: the save takes them off every own rule (items not
     *  loaded included); the loaded items and the changes made so far show it at once. A new role has no rules on
     *  items yet. */
    private removeEverywhere(keys: readonly string[]): void {
        this.updateRemovals(keys, (actions, action) => actions.set(action, ++this.sequence));
    }

    /** Ticking an action again: unticking it everywhere is called off, and the items show what they held. */
    private cancelRemovals(keys: readonly string[]): void {
        this.updateRemovals(keys, (actions, action) => actions.delete(action));
    }

    private updateRemovals(
        keys: readonly string[],
        apply: (actions: Map<ActionCode, number>, action: ActionCode) => void
    ): void {
        const catalog = this.catalog();
        if (!this.isEditMode() || !catalog) return;
        const actionsByResource = new Map<string, ActionCode[]>();
        for (const key of keys) {
            // Extension row codes contain `:` themselves; the action is always the last part.
            const separator = key.lastIndexOf(':');
            const resourceCode = key.slice(0, separator);
            const action = key.slice(separator + 1) as ActionCode;
            actionsByResource.set(resourceCode, [...(actionsByResource.get(resourceCode) ?? []), action]);
        }
        this.removals.update((removals) => {
            const next = new Map(removals);
            for (const [resourceCode, actions] of actionsByResource) {
                for (const [kind, removable] of removableEverywhere(catalog, resourceCode, actions)) {
                    const kindActions = new Map(next.get(kind) ?? []);
                    for (const action of removable) apply(kindActions, action);
                    if (kindActions.size > 0) next.set(kind, kindActions);
                    else next.delete(kind);
                }
            }
            return next;
        });
    }

    private loadEntityRows(roleId: number): void {
        this.entityRowsLoading.set(true);
        loadRoleEntityRows(this.entityPermissionsApi, roleId)
            .pipe(
                finalize(() => this.entityRowsLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((rows) => this.entityRows.set(rows));
    }

    /** The Default Actions, with the new-items setting of each type whose setting the admin changed. */
    private permissionsPayload(): RolePermission[] {
        const entries = setToRolePermissions(this.selectedPermissions());
        const saved = this.savedAutoGrant();
        for (const [resourceType, value] of this.autoGrantNewEntities()) {
            if (value === (saved.get(resourceType) ?? true)) continue;
            const entry = entries.find((candidate) => candidate.resource_type === resourceType);
            if (entry) entry.auto_grant_new_entities = value;
            else entries.push({ resource_type: resourceType, actions: [], auto_grant_new_entities: value });
        }
        return entries;
    }

    private groupRows(groupKey: string): PermissionMatrixRow[] {
        return this.matrixGroups().find((group) => group.key === groupKey)?.rows ?? [];
    }
}

/** The actions unticked for every item, as the role save takes them. */
function removedPayload(removed: RemovedEverywhere): RemoveActionsEverywhere[] {
    return Array.from(removed, ([entityKind, actions]) => ({ entity_kind: entityKind, actions: [...actions] }));
}
