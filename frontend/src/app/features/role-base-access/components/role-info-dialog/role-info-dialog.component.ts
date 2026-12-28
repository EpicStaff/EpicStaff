import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, UserAvatarComponent } from '@shared/components';
import {
    ActionCode,
    CatalogResponse,
    DuplicateRoleResponse,
    GetRoleResponse,
    ResourceCode,
    RolePermission,
} from '@shared/models';
import { finalize } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { RoleDisplayNamePipe } from '../../../../shared/pipes/role-display-name.pipe';
import { RoleAccessDraft } from '../../services/role-access-draft';
import { RoleAccessRowsLoader } from '../../services/role-access-rows-loader';
import { defaultActionKeys, roleAccessResources } from '../../utils/role-access.util';
import { CopyRoleDialogComponent, CopyRoleDialogData } from '../copy-role-dialog/copy-role-dialog.component';
import {
    CreateRoleDialogComponent,
    CreateRoleDialogData,
    CreateRoleDialogResult,
} from '../create-role-dialog/create-role-dialog.component';
import { PermissionExtensionRowsService } from '../permissions-table/permission-extension-rows.service';
import { PermissionsTableComponent } from '../permissions-table/permissions-table.component';

@Component({
    selector: 'app-role-info-dialog',
    templateUrl: './role-info-dialog.component.html',
    styleUrls: ['./role-info-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        PermissionsTableComponent,
        UserAvatarComponent,
        MatTooltip,
        RoleDisplayNamePipe,
    ],
    providers: [PermissionExtensionRowsService, RoleAccessDraft, RoleAccessRowsLoader],
})
export class RoleInfoDialogComponent implements OnInit {
    private dialogRef = inject(DialogRef);
    private dialog = inject(Dialog);
    private destroyRef = inject(DestroyRef);
    private permissionsService = inject(PermissionsService);
    /** Rows extensions (e.g. plugins) add; a built-in role shows the defaults each extension gives it. */
    protected readonly extensionRows = inject(PermissionExtensionRowsService);
    /** What the role holds, as the editor computes it; read-only here. */
    private readonly draft = inject(RoleAccessDraft);
    /** Loads the role's items into the draft. */
    protected readonly rowsLoader = inject(RoleAccessRowsLoader);

    readonly role = inject<GetRoleResponse>(DIALOG_DATA);
    readonly catalog = computed<CatalogResponse | null>(() => this.permissionsService.catalog());

    /** Whether the first rows and summaries of the role's items are loading; until they land the top cells are not
     *  known, so the table waits. */
    readonly entityRowsLoading = signal(false);

    /** A built-in role belongs to no organization: its items are those of the active one. */
    protected readonly entityOrgId: number | null = this.role.is_built_in
        ? inject(ActiveOrgService).activeOrgId()
        : null;

    /** A built-in role without an active organization has no items to show. */
    protected readonly showsItems = !this.role.is_built_in || this.entityOrgId !== null;

    /** The global built-in Superadmin role: shown with every catalog permission, since a superadmin's authority over
     *  the catalog comes from the account. Its extension rows show what the role holds, like any built-in role's. */
    private readonly isSuperadminRole = this.role.is_built_in && this.role.name === 'Superadmin';

    /** What the table shows as ticked: the future permissions and the extension cells together. */
    readonly matrixSelection = computed<ReadonlySet<string>>(() => {
        const catalog = this.catalog();
        return new Set([...(catalog ? defaultActionKeys(catalog, this.draft) : []), ...this.extensionRows.selected()]);
    });

    /** Extension rows that could not be loaded. */
    readonly extensionNotice = computed<string | null>(() => {
        const failures = this.extensionRows.loadFailures();
        return failures.length > 0 ? failures.map((failure) => failure.message).join(' ') : null;
    });

    ngOnInit() {
        this.permissionsService
            .loadCatalog()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((catalog) => this.showRole(catalog));
        // No organization: a built-in role then shows its rows in every organization the actor can read.
        this.extensionRows.loadForRole(this.role.id);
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

    /** The draft holds the role as saved; the first rows and summaries of its items are loaded into it. A role shown
     *  without items (a built-in role outside any organization) has no rule on one there: its top cells are its
     *  future permissions. */
    private showRole(catalog: CatalogResponse): void {
        this.draft.load(roleAccessResources(catalog), this.savedPermissions(catalog));
        this.entityRowsLoading.set(true);
        this.rowsLoader
            .openRole(this.showsItems ? { roleId: this.role.id, orgId: this.entityOrgId } : null)
            .pipe(
                finalize(() => this.entityRowsLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    /** The role's future permissions; the Superadmin role is shown with every catalog permission, since a superadmin's
     *  authority over the catalog comes from the account. */
    private savedPermissions(catalog: CatalogResponse): RolePermission[] {
        if (!this.isSuperadminRole) return this.role.permissions;
        return catalog.resource_types.map((resourceType) => ({
            resource_type: resourceType.code,
            actions: [...resourceType.applicable_actions],
        }));
    }
}
