import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, UserAvatarComponent } from '@shared/components';
import {
    ActionCode,
    CatalogAction,
    CatalogResponse,
    DuplicateRoleResponse,
    GetRoleResponse,
    ResourceCode,
} from '@shared/models';
import { rolePermissionsToSet } from '@shared/utils';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { RoleDisplayNamePipe } from '../../../../shared/pipes/role-display-name.pipe';
import { RoleEntityPermissionsApiService } from '../../services/admin/role-entity-permissions-api.service';
import {
    defaultActionsByResource,
    entityActionColumns,
    entityActionStates,
    FLAT_ENTITY_KINDS_OF_RESOURCE,
    loadRoleEntityRows,
    RoleEntityRows,
} from '../../utils/role-entity-action-states.util';
import { CopyRoleDialogComponent, CopyRoleDialogData } from '../copy-role-dialog/copy-role-dialog.component';
import {
    CreateRoleDialogComponent,
    CreateRoleDialogData,
    CreateRoleDialogResult,
} from '../create-role-dialog/create-role-dialog.component';
import { PermissionExtensionRowsService } from '../permissions-table/permission-extension-rows.service';
import { ResourceActionState } from '../permissions-table/permission-matrix.model';
import { PermissionsTableComponent } from '../permissions-table/permissions-table.component';
import { RoleEntityPermissionsListComponent } from '../role-entity-permissions-list/role-entity-permissions-list.component';
import { RoleFileEntityPermissionsTreeComponent } from '../role-file-entity-permissions-tree/role-file-entity-permissions-tree.component';

@Component({
    selector: 'app-role-info-dialog',
    templateUrl: './role-info-dialog.component.html',
    styleUrls: ['./role-info-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        PermissionsTableComponent,
        RoleEntityPermissionsListComponent,
        RoleFileEntityPermissionsTreeComponent,
        UserAvatarComponent,
        MatTooltip,
        RoleDisplayNamePipe,
    ],
    providers: [PermissionExtensionRowsService],
})
export class RoleInfoDialogComponent implements OnInit {
    private dialogRef = inject(DialogRef);
    private dialog = inject(Dialog);
    private destroyRef = inject(DestroyRef);
    private permissionsService = inject(PermissionsService);
    private readonly entityPermissionsApi = inject(RoleEntityPermissionsApiService);
    /** Rows extensions (e.g. plugins) add; a built-in role shows the defaults each extension gives it. */
    protected readonly extensionRows = inject(PermissionExtensionRowsService);

    readonly role = inject<GetRoleResponse>(DIALOG_DATA);
    readonly catalog = computed<CatalogResponse | null>(() => this.permissionsService.catalog());

    /** A built-in role belongs to no organization: its items are those of the active one. */
    protected readonly entityOrgId: number | null = this.role.is_built_in
        ? inject(ActiveOrgService).activeOrgId()
        : null;

    /** A built-in role without an active organization has no items to show. */
    protected readonly showsItems = !this.role.is_built_in || this.entityOrgId !== null;

    /** The global built-in Superadmin role: shown with every catalog permission, since a superadmin's authority over
     *  the catalog comes from the account. Its extension rows show what the role holds, like any built-in role's. */
    private readonly isSuperadminRole = this.role.is_built_in && this.role.name === 'Superadmin';

    readonly selectedPermissions = computed<Set<string>>(() => {
        const catalog = this.permissionsService.catalog();
        if (catalog && this.isSuperadminRole) {
            const all = new Set<string>();
            for (const rt of catalog.resource_types) {
                for (const action of rt.applicable_actions) {
                    all.add(`${rt.code}:${action}`);
                }
            }
            return all;
        }
        return rolePermissionsToSet(this.role.permissions);
    });

    /** What the table shows as ticked: catalog permissions and extension cells together. */
    readonly matrixSelection = computed<ReadonlySet<string>>(
        () => new Set([...this.selectedPermissions(), ...this.extensionRows.selected()])
    );

    /** What the role holds on the items, loaded once. */
    private readonly entityRows = signal<RoleEntityRows>(new Map());

    /** By cell key: whether all, some or none of the items of a type hold the action. */
    readonly resourceActionStates = computed<ReadonlyMap<string, ResourceActionState>>(() => {
        const catalog = this.catalog();
        return catalog ? entityActionStates(catalog, this.entityRows(), [], this.selectedPermissions()) : new Map();
    });

    /** "Apply Default Actions to new {items}" of a custom role; a built-in role has none (the column hides). */
    readonly autoGrantNewEntities: ReadonlyMap<string, boolean> | null = this.role.is_built_in
        ? null
        : new Map(
              this.role.permissions.flatMap((entry) =>
                  entry.auto_grant_new_entities === undefined
                      ? []
                      : [[entry.resource_type, entry.auto_grant_new_entities] as const]
              )
          );

    protected readonly entityColumns = computed<ReadonlyMap<string, CatalogAction[]>>(() => {
        const catalog = this.catalog();
        return catalog ? entityActionColumns(catalog) : new Map();
    });

    protected readonly defaultActions = computed(() => defaultActionsByResource(this.selectedPermissions()));

    protected readonly flatEntityKinds = FLAT_ENTITY_KINDS_OF_RESOURCE;
    protected readonly filesResource: string = ResourceCode.Files;

    /** Extension rows that could not be loaded. */
    readonly extensionNotice = computed<string | null>(() => {
        const failures = this.extensionRows.loadFailures();
        return failures.length > 0 ? failures.map((failure) => failure.message).join(' ') : null;
    });

    ngOnInit() {
        this.permissionsService.loadCatalog().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        // No organization: a built-in role then shows its rows in every organization the actor can read.
        this.extensionRows.loadForRole(this.role.id);
        if (this.showsItems) {
            loadRoleEntityRows(this.entityPermissionsApi, this.role.id, this.entityOrgId ?? undefined)
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((rows) => this.entityRows.set(rows));
        }
    }

    /** Actor may duplicate this role if they can create roles in at least one org. */
    canDuplicate(): boolean {
        if (this.permissionsService.isSuperadmin) return true;
        return this.permissionsService.orgsWith(ResourceCode.Roles, ActionCode.Create).length > 0;
    }

    /** Closes the read-only view and copies the role in the backend; a copy in the role's own organization opens in
     *  the editor. */
    onDuplicate(): void {
        if (!this.canDuplicate()) return;
        const source = this.role;
        this.dialogRef.close();
        this.dialog
            .open<DuplicateRoleResponse, CopyRoleDialogData>(CopyRoleDialogComponent, {
                width: '480px',
                disableClose: true,
                data: { source },
            })
            // This dialog is closed by then; `closed` emits once and completes.
            .closed.subscribe((copy) => {
                if (!copy || copy.org_id !== source.org_id) return;
                this.dialog.open<CreateRoleDialogResult, CreateRoleDialogData>(CreateRoleDialogComponent, {
                    width: 'calc(100vw - 2rem)',
                    height: 'calc(100vh - 2rem)',
                    disableClose: true,
                    data: { role: copy },
                });
            });
    }

    onClose(): void {
        this.dialogRef.close();
    }
}
