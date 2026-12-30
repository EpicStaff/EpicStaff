import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    input,
    linkedSignal,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    ActivateButtonComponent,
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    ButtonComponent,
    ConfirmationDialogService,
    DeleteButtonComponent,
    dialogShellConfig,
    EditButtonComponent,
    largeDialogShellConfig,
    LoadingSpinnerComponent,
    SearchComponent,
    SelectItem,
    StatusBadgeComponent,
    StopButtonComponent,
    TableColumnPickerComponent,
    TableRow,
    ViewButtonComponent,
} from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, GetOrganizationResponse, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { escapeHtml } from '@shared/utils';
import { combineLatest, debounceTime, EMPTY, finalize } from 'rxjs';
import { catchError, distinctUntilChanged, filter, switchMap, tap } from 'rxjs/operators';

import { CurrentUserRefreshService } from '../../../../../services/auth/current-user-refresh.service';
import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../services/notifications';
import { SystemInfoService } from '../../../../about/services/system-info.service';
import { AdminsCellComponent } from '../../../components/admins-cell/admins-cell.component';
import {
    AllowedModelsViewDialogComponent,
    AllowedModelsViewDialogData,
} from '../../../components/allowed-models-view-dialog/allowed-models-view-dialog.component';
import { CreateOrganizationDialogComponent } from '../../../components/create-organization-dialog/create-organization-dialog.component';
import { OrgAvatarComponent } from '../../../components/org-avatar/org-avatar.component';
import { OrganizationsStorageService } from '../../../services/admin/organizations-storage.service';
import { HardDeleteFlowService } from '../../../services/hard-delete-flow.service';
import {
    accessStatusTone,
    buildOrganizationDeleteContent,
    formatRetentionDays,
    instanceDefaultTimezoneLabel,
    rbacErrorMessage,
} from '../../../utils';

const MISSING_VALUE = '—';

const STATUS_ITEMS: SelectItem[] = [
    { name: 'Active', value: true },
    { name: 'Deactivated', value: false },
];

@Component({
    selector: 'app-organizations-tab',
    templateUrl: './organizations-tab.component.html',
    styleUrls: ['./organizations-tab.component.scss'],
    imports: [
        AppTableComponent,
        AppTableCellDirective,
        TableColumnPickerComponent,
        ButtonComponent,
        SearchComponent,
        LoadingSpinnerComponent,
        StatusBadgeComponent,
        OrgAvatarComponent,
        AdminsCellComponent,
        StopButtonComponent,
        EditButtonComponent,
        ActivateButtonComponent,
        DeleteButtonComponent,
        ViewButtonComponent,
        UserDatePipe,
        MatTooltip,
        TooltipOnOverflowDirective,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class OrganizationsTabComponent {
    /** `?search=`, bound from the URL: seeds the search box, as a link to one item does. */
    readonly search = input<string>();

    // Takes the focus when an action removes or swaps the row button that had it.
    private readonly mainAction = viewChild<ButtonComponent>('mainAction');

    private dialog = inject(Dialog);
    private destroyRef = inject(DestroyRef);
    private confirmation = inject(ConfirmationDialogService);
    private organizationStorage = inject(OrganizationsStorageService);
    private toast = inject(ToastService);
    private permissionsService = inject(PermissionsService);
    private hardDeleteFlow = inject(HardDeleteFlowService);
    private currentUserRefresh = inject(CurrentUserRefreshService);
    // loaded by the sidenav
    private readonly systemInfo = inject(SystemInfoService).systemInfo;

    searchTerm = linkedSignal(() => this.search() ?? '');
    statusFilter = signal<boolean[]>([]);
    isLoading = signal(true);
    readonly reloadTrigger = signal(0);

    /** Superadmin-only: create/deactivate/reactivate are platform actions per catalog. */
    readonly isSuperadmin = this.permissionsService.isSuperadmin;

    protected readonly statusTone = accessStatusTone;

    readonly columns: AppTableColumnDef[] = [
        { key: 'organization', label: 'Organization', width: '200px', pinned: 'start' },
        { key: 'admin', label: 'Admin', width: 'minmax(180px, 2fr)', hideable: false },
        { key: 'members', label: 'Members', width: 'minmax(100px, 1fr)', hideable: false },
        { key: 'sessions', label: 'Sessions', width: 'minmax(120px, 1fr)', headerGroup: 'Retention' },
        { key: 'auditEvents', label: 'Audit Events', width: 'minmax(140px, 1fr)', headerGroup: 'Retention' },
        { key: 'conversations', label: 'Conversations', width: 'minmax(150px, 1fr)', headerGroup: 'Retention' },
        { key: 'retentionTimezone', label: 'Timezone', width: 'minmax(190px, 1fr)', headerGroup: 'Retention' },
        { key: 'created', label: 'Created', width: 'minmax(120px, 1.5fr)' },
        {
            key: 'status',
            label: 'Status',
            width: 'minmax(120px, 1.5fr)',
            filterItems: STATUS_ITEMS,
            filterServerSide: true,
        },
        { key: 'auditVisibility', label: 'Audit visibility', width: 'minmax(160px, 1fr)', hiddenByDefault: true },
        { key: 'actions', label: 'Actions', width: 'max-content', pinned: 'end' },
    ];

    organizations = this.organizationStorage.listedOrganizations;

    tableData = computed<TableRow[]>(() => this.organizations().map((org) => this.orgToRow(org)));

    private readonly filters$ = combineLatest([
        toObservable(this.statusFilter),
        toObservable(this.searchTerm).pipe(debounceTime(300), distinctUntilChanged()),
        toObservable(this.reloadTrigger),
    ]);

    constructor() {
        this.filters$
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                tap(() => this.isLoading.set(true)),
                switchMap(([statusFilter, searchTerm]) =>
                    this.organizationStorage
                        .listOrganizations({
                            is_active: statusFilter.length ? statusFilter : undefined,
                            search: searchTerm || undefined,
                        })
                        .pipe(
                            catchError((err: HttpErrorResponse) => {
                                this.toast.error(rbacErrorMessage(err, 'Failed to load organizations.'));

                                return EMPTY;
                            }),
                            finalize(() => this.isLoading.set(false))
                        )
                )
            )
            .subscribe();
    }

    showDeactivateOrg(row: TableRow): boolean {
        return this.isSuperadmin && row['status'] === 'active';
    }

    showReactivateOrg(row: TableRow): boolean {
        return this.isSuperadmin && row['status'] !== 'active';
    }

    onFilterChange(event: { key: string; values: unknown[] }): void {
        if (event.key !== 'status') return;
        this.statusFilter.set(event.values as boolean[]);
    }

    onCreateOrganization(): void {
        if (!this.isSuperadmin) return;
        const ref = this.dialog.open(CreateOrganizationDialogComponent, largeDialogShellConfig());
        this.refreshOnClose(ref);
    }

    onEditOrganization(row: TableRow): void {
        const org = this.organizations().find((o) => o.id === row['id']);
        if (!org) return;
        const ref = this.dialog.open(
            CreateOrganizationDialogComponent,
            largeDialogShellConfig({
                data: org,
            })
        );
        this.refreshOnClose(ref);
    }

    onViewAllowedModels(row: TableRow): void {
        this.dialog.open<void, AllowedModelsViewDialogData>(
            AllowedModelsViewDialogComponent,
            dialogShellConfig({
                data: { organizationId: row['id'] as number, organizationName: row['name'] as string },
            })
        );
    }

    private refreshOnClose(ref: DialogRef<unknown, CreateOrganizationDialogComponent>): void {
        ref.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result) => {
            if (result) {
                this.reloadTrigger.update((count) => count + 1);
            }
        });
    }

    onDeactivateOrganization(row: TableRow): void {
        if (!this.isSuperadmin) return;
        const id = row['id'] as number;
        this.confirmation
            .confirm({
                title: 'Deactivate the organization?',
                message: `The ${escapeHtml(row['name'] as string)} organization will be deactivated, but all data will be preserved.`,
                caution: 'Access will be revoked for all members of this organization',
                type: 'danger',
                confirmText: 'Deactivate',
                cancelText: 'Cancel',
            })
            .pipe(
                filter((confirmed) => confirmed === true),
                switchMap(() =>
                    this.organizationStorage.deactivateOrganization(id).pipe(
                        catchError((err: HttpErrorResponse) => {
                            this.toast.error(rbacErrorMessage(err, 'Failed to deactivate organization.'));
                            return EMPTY;
                        })
                    )
                ),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.onMembershipChanged('Organization deactivated successfully'));
    }

    onReactivateOrganization(row: TableRow): void {
        if (!this.isSuperadmin) return;
        const id = row['id'] as number;
        this.organizationStorage
            .reactivateOrganization(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => this.onMembershipChanged('Organization reactivated successfully'),
                error: (err: HttpErrorResponse) =>
                    this.toast.error(rbacErrorMessage(err, 'Failed to reactivate organization.')),
            });
    }

    onDeleteOrganization(row: TableRow): void {
        if (!this.isSuperadmin) return;
        const id = row['id'] as number;
        const name = row['name'] as string;
        this.hardDeleteFlow
            .run(
                (dryRun, verificationPhrase) =>
                    this.organizationStorage.deleteOrganization(id, dryRun, verificationPhrase),
                (report) => buildOrganizationDeleteContent(name, report),
                {
                    title: 'Delete the organization?',
                    verificationTarget: name,
                    successMessage: 'Organization deleted successfully',
                    previewErrorFallback: 'Failed to preview organization deletion.',
                    deleteErrorFallback: 'Failed to delete organization.',
                }
            )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((deleted) => {
                if (!deleted) return;
                this.focusMainAction();
                this.refreshAfterMembershipChange();
            });
    }

    canEditRow(row: TableRow): boolean {
        return this.permissionsService.canInOrg(row['id'] as number, ResourceCode.Organizations, ActionCode.Update);
    }

    /**
     * After an organization was deactivated or reactivated: the signed-in user's organizations follow, so the
     * account menu shows the change and an active org that was just deactivated is replaced (the refresh says so).
     */
    private onMembershipChanged(successMessage: string): void {
        this.toast.success(successMessage);
        this.focusMainAction();
        this.refreshAfterMembershipChange();
    }

    /**
     * Brings the signed-in user up to date, then reloads the list with the search and status filter it shows, so the
     * table shows what the server now holds after the action (an org switch on the way also clears this list).
     */
    private refreshAfterMembershipChange(): void {
        this.currentUserRefresh
            .refreshAfterMembershipChange()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.reloadTrigger.update((count) => count + 1));
    }

    private focusMainAction(): void {
        this.mainAction()?.focus();
    }

    private orgToRow(org: GetOrganizationResponse): TableRow {
        const config = org.config;
        // No config row yet: the backend sends no retention, so none is shown.
        const retention = (days: number | undefined): string =>
            days === undefined ? MISSING_VALUE : formatRetentionDays(days);
        return {
            id: org.id,
            name: org.name,
            admins: org.admins,
            members: org.member_count,
            sessions: retention(config?.sessions_effective_days),
            auditEvents: retention(config?.audit_effective_days),
            conversations: retention(config?.conversations_effective_days),
            retentionTimezone: config
                ? (config.retention_timezone ?? instanceDefaultTimezoneLabel(this.systemInfo()?.timezone))
                : MISSING_VALUE,
            auditVisibility: retention(config?.audit_retention_days),
            created: org.created_at,
            status: org.is_active ? 'active' : 'deactivated',
        };
    }
}
