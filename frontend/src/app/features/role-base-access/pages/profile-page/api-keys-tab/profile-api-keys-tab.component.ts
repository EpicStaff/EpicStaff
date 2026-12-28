import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    ButtonComponent,
    ConfirmationDialogService,
    DeleteButtonComponent,
    dialogShellConfig,
    StatusBadgeComponent,
    StopButtonComponent,
    TableRow,
} from '@shared/components';
import { ApiKeyStatus } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { extractServerMessage, getRelativeTime } from '@shared/utils';
import { EMPTY, switchMap } from 'rxjs';
import { finalize } from 'rxjs/operators';

import { ActiveOrgService } from '../../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../../services/auth/profile.service';
import { ToastService } from '../../../../../services/notifications';
import { CreateApiKeyDialogComponent } from '../../../components/create-api-key-dialog/create-api-key-dialog.component';
import { ProfileApiKeysStorageService } from '../../../services/profile-api-keys-storage.service';
import {
    accessStatusTone,
    API_KEY_STATUS_ORDER,
    apiKeyExpiresLabel,
    apiKeyExpiryUrgency,
    apiKeyStatusIcon,
    apiKeyStatusLabel,
    getProfileDeleteConfirmationData,
    getProfileRevokeConfirmationData,
} from '../../../utils';

@Component({
    selector: 'app-profile-api-keys-tab',
    templateUrl: './profile-api-keys-tab.component.html',
    styleUrls: ['./profile-api-keys-tab.component.scss'],
    imports: [
        AppTableComponent,
        AppTableCellDirective,
        ButtonComponent,
        UserDatePipe,
        MatTooltip,
        StatusBadgeComponent,
        AppSvgIconComponent,
        StopButtonComponent,
        DeleteButtonComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ProfileApiKeysTabComponent implements OnInit {
    // Takes the focus when a row action removes the button that had it.
    private readonly createButton = viewChild.required<ButtonComponent>('createButton');

    private currentUserService = inject(ProfileService);
    private apiKeysStorage = inject(ProfileApiKeysStorageService);
    private destroyRef = inject(DestroyRef);
    private dialog = inject(Dialog);
    private toast = inject(ToastService);
    private confirmation = inject(ConfirmationDialogService);
    private activeOrgService = inject(ActiveOrgService);

    private readonly keys = this.apiKeysStorage.keys;
    protected readonly hasActiveOrg = computed(() => this.activeOrgService.activeOrgId() !== null);
    /** The key limit is per organization, so only the active organization's keys count towards it. */
    protected readonly activeCount = computed(
        () =>
            this.keys().filter(
                (k) => k.status === ApiKeyStatus.ACTIVE && k.org_id === this.activeOrgService.activeOrgId()
            ).length
    );

    protected readonly tableData = computed<TableRow[]>(() => {
        const items = this.keys().map((k) => ({
            id: k.id,
            name: k.name,
            orgName: k.org_name,
            key: k.prefix + '...',
            created: k.created_at,
            expiresAt: k.expires_at,
            expiresLabel: apiKeyExpiresLabel(k),
            expiryUrgency: apiKeyExpiryUrgency(k),
            lastUsedLabel: getRelativeTime(k.last_used_at),
            status: k.status,
        }));

        return items.sort((a, b) => API_KEY_STATUS_ORDER.get(a.status)! - API_KEY_STATUS_ORDER.get(b.status)!);
    });

    /** A superadmin may work in an organization they are not a member of; its name is then unknown here. */
    protected readonly activeOrgLabel = computed(() => {
        const activeOrgId = this.activeOrgService.activeOrgId();
        const membership = this.currentUserService
            .currentUserSignal()
            ?.memberships.find((m) => m.organization.id === activeOrgId);
        return membership?.organization.name ?? 'this organization';
    });

    protected readonly maxCountReached = computed(() => this.activeCount() >= this.MAX_PERSONAL_KEYS);
    protected readonly canCreate = computed(() => this.hasActiveOrg() && !this.maxCountReached());
    protected readonly createTooltip = computed(() => {
        if (!this.hasActiveOrg()) return 'Select an organization to create an API key';
        return this.maxCountReached() ? 'Maximum active API keys reached in this organization' : 'Create API key';
    });

    protected readonly MAX_PERSONAL_KEYS = 5;

    protected readonly columns: AppTableColumnDef[] = [
        { key: 'name', label: 'NAME', width: 'minmax(140px, 2fr)' },
        { key: 'orgName', label: 'ORGANIZATION', width: 'minmax(140px, 1.5fr)' },
        { key: 'key', label: 'API KEY', width: 'minmax(120px, 1.2fr)' },
        { key: 'created', label: 'CREATED', width: 'minmax(110px, 1fr)' },
        { key: 'expires', label: 'EXPIRES', width: 'minmax(100px, 1fr)' },
        { key: 'lastUsed', label: 'LAST USED', width: 'minmax(100px, 1fr)' },
        { key: 'status', label: 'STATUS', width: '110px', align: 'center' },
        { key: 'actions', label: 'ACTIONS', width: '110px', align: 'end' },
    ];

    ngOnInit() {
        this.fetchApiKeys();
    }

    /** Revoke is offered only for active keys. */
    canRevokeRow(row: TableRow): boolean {
        return row['status'] === ApiKeyStatus.ACTIVE;
    }

    onCreateKey(): void {
        const dialogRef = this.dialog.open(CreateApiKeyDialogComponent, dialogShellConfig());

        dialogRef.closed
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.fetchApiKeys())
            )
            .subscribe();
    }

    onRevokeKey(row: TableRow): void {
        const id = row['id'] as number;
        const name = row['name'] as string;
        this.confirmation
            .confirm(getProfileRevokeConfirmationData(name))
            .pipe(
                switchMap((confirmed) => (confirmed === true ? this.currentUserService.revokeApiKey(id) : EMPTY)),
                finalize(() => this.fetchApiKeys()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.toast.success(`"${name}" was revoked`);
                    this.createButton().focus();
                },
                error: (err) => this.toast.error(extractServerMessage(err) ?? 'Failed to revoke API key'),
            });
    }

    onDeleteKey(row: TableRow): void {
        const id = row['id'] as number;
        const name = row['name'] as string;
        const isActive = row['status'] === ApiKeyStatus.ACTIVE;
        this.confirmation
            .confirm(getProfileDeleteConfirmationData(name, isActive))
            .pipe(
                switchMap((confirmed) => (confirmed === true ? this.currentUserService.deleteApiKey(id) : EMPTY)),
                finalize(() => this.fetchApiKeys()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.toast.success(`"${name}" was deleted`);
                    this.createButton().focus();
                },
                error: (err) => this.toast.error(extractServerMessage(err) ?? 'Failed to delete API key'),
            });
    }

    private fetchApiKeys(): void {
        this.apiKeysStorage
            .refresh()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                error: (err) => this.toast.error(extractServerMessage(err) ?? 'Failed to load API keys'),
            });
    }

    protected readonly ApiKeyStatus = ApiKeyStatus;
    protected readonly statusLabel = apiKeyStatusLabel;
    protected readonly statusIcon = apiKeyStatusIcon;
    protected readonly statusTone = accessStatusTone;
}
