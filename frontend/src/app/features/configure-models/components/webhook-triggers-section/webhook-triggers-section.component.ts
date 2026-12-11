import { Dialog } from '@angular/cdk/dialog';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    Injector,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import {
    AuthorshipDetailsDialogService,
    AuthorshipDetailsSource,
    ButtonComponent,
    ConfirmationDialogService,
    CopyButtonComponent,
    FetchErrorStateComponent,
    LoadingSpinnerComponent,
    SearchComponent,
    SelectComponent,
    SelectItem,
    WEBHOOK_TRIGGER_DIALOG_TITLE_ID,
    WebhookLegacyUrlComponent,
    WebhookLegacyUrlStopCheck,
    WebhookTriggerDialogComponent,
    WebhookTriggerDialogData,
    WebhookTriggerEnabledSwitchComponent,
    WebhookTriggerSwitchCheck,
} from '@shared/components';
import { HasPermissionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import {
    ActionCode,
    isWebhookTriggerOffline,
    ResourceCode,
    WebhookTriggerAuthKind,
    WebhookTriggerModel,
    webhookTriggerName,
} from '@shared/models';
import {
    WEBHOOK_TRIGGER_SWITCH_NEEDS_FLOWS_USE_MESSAGE,
    WebhookTriggerEditDecision,
    WebhookTriggerEditPermissionService,
    WebhookTriggerService,
} from '@shared/services';
import { movedToRecycleBinMessage, takeQueryParams } from '@shared/utils';
import { finalize, map } from 'rxjs';

import { LoadingState } from '../../../../core/enums/loading-state.enum';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';

/** Why a pressed "Stop old URL" goes no further, as the read-only Edit dialog explains it for an edit. */
const STOP_LEGACY_URL_NEEDS_FLOWS_USE_MESSAGE =
    "You can't stop the old URL because flows use this trigger and you don't have the Use permission on flows.";

/** A decision on a card action the backend refuses as it refuses an edit: "Stop old URL" or the switch. */
type CardActionDecision = { allowed: true } | { allowed: false; reason: string | null };

/** The card's note on who may send, or null when anyone may (the default, not worth a badge). */
function sendersBadge(trigger: WebhookTriggerModel): string | null {
    if (trigger.source_mode !== 'list') return null;
    const count = trigger.allowed_source_cidrs?.length ?? 0;
    // "Senders", not "addresses": the Telegram entry is a named set of ranges, not an address.
    return `${count} allowed ${count === 1 ? 'sender' : 'senders'}`;
}

const TRIGGER_TYPES: Record<WebhookTriggerAuthKind, { label: string; icon: string }> = {
    webhook: { label: 'Webhook', icon: 'ti-world' },
    telegram: { label: 'Telegram', icon: 'ti-brand-telegram' },
};

function splitLiveUrl(trigger: WebhookTriggerModel): { urlHead: string; urlTail: string } {
    const url = trigger.live_url ?? '';
    const tail = `/${trigger.path}`;
    return url.endsWith(tail) ? { urlHead: url.slice(0, -tail.length), urlTail: tail } : { urlHead: url, urlTail: '' };
}

@Component({
    selector: 'app-webhook-triggers-section',
    templateUrl: './webhook-triggers-section.component.html',
    styleUrls: ['./webhook-triggers-section.component.scss'],
    imports: [
        ButtonComponent,
        LoadingSpinnerComponent,
        HasPermissionDirective,
        FetchErrorStateComponent,
        CdkMenuTrigger,
        CdkMenu,
        CdkMenuItem,
        CopyButtonComponent,
        MatTooltip,
        TooltipOnOverflowDirective,
        WebhookLegacyUrlComponent,
        WebhookTriggerEnabledSwitchComponent,
        SearchComponent,
        SelectComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WebhookTriggersSectionComponent implements OnInit {
    private readonly addButton = viewChild('addButton', { read: ButtonComponent });

    private service = inject(WebhookTriggerService);
    private dialog = inject(Dialog);
    private confirmationDialogService = inject(ConfirmationDialogService);
    private readonly authorshipDetailsDialog = inject(AuthorshipDetailsDialogService);
    private toastService = inject(ToastService);
    private readonly editPermission = inject(WebhookTriggerEditPermissionService);
    private destroyRef = inject(DestroyRef);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private readonly injector = inject(Injector);
    private readonly permissions = inject(PermissionsService);
    private readonly route = inject(ActivatedRoute);
    private readonly router = inject(Router);
    // `?triggerId=`, taken from the URL at init and opened after the first load
    private linkedTriggerId: string | undefined;

    status = signal<LoadingState>(LoadingState.IDLE);
    triggers = signal<WebhookTriggerModel[]>([]);
    /** Set while a pressed Edit checks whether the trigger may be edited, so repeated presses start no second check. */
    protected readonly isEditCheckPending = signal(false);

    protected readonly searchQuery = signal('');
    protected readonly typeFilter = signal<WebhookTriggerAuthKind | null>(null);
    protected readonly typeOptions: SelectItem[] = [
        { name: 'All Types', value: null },
        { name: 'Webhook', value: 'webhook' },
        { name: 'Telegram', value: 'telegram' },
    ];

    displayedTriggers = computed(() =>
        this.triggers().map((t) => {
            const isOffline = isWebhookTriggerOffline(t);
            const type: WebhookTriggerAuthKind = t.auth?.kind ?? 'webhook';
            return {
                ...t,
                name: webhookTriggerName(t),
                sendersBadge: sendersBadge(t),
                isOffline,
                statusLabel: isOffline ? 'Offline' : 'Online',
                type,
                typeLabel: TRIGGER_TYPES[type].label,
                typeIcon: TRIGGER_TYPES[type].icon,
                ...splitLiveUrl(t),
            };
        })
    );

    protected readonly filteredTriggers = computed(() => {
        const query = this.searchQuery().trim().toLowerCase();
        const type = this.typeFilter();
        return this.displayedTriggers().filter(
            (t) =>
                (!type || t.type === type) &&
                (!query || t.name.toLowerCase().includes(query) || (t.live_url ?? '').toLowerCase().includes(query))
        );
    });
    /**
     * Shows "Stop old URL" to a user who may update webhook triggers, as the Edit button is shown. Like Edit, the
     * press then checks the flows using the trigger (`legacyUrlStopCheck`): the backend also wants Flows:Use for them.
     */
    protected readonly canUpdateTriggers = computed(() =>
        this.permissions.can(ResourceCode.Webhooks, ActionCode.Update)
    );
    /**
     * The decision a pressed Edit gets, applied to "Stop old URL": where Edit opens read-only, the stop is refused
     * with the reason instead of asking for a confirmation that the backend would answer with a 403.
     */
    protected readonly legacyUrlStopCheck: WebhookLegacyUrlStopCheck = (triggerId) =>
        this.editPermission
            .decideEdit(triggerId)
            .pipe(map((decision) => this.toCardActionDecision(decision, STOP_LEGACY_URL_NEEDS_FLOWS_USE_MESSAGE)));
    /** The same check for the Online / Offline switch, which the backend refuses as it refuses an edit. */
    protected readonly enabledSwitchCheck: WebhookTriggerSwitchCheck = (triggerId) =>
        this.editPermission
            .decideEdit(triggerId)
            .pipe(
                map((decision) => this.toCardActionDecision(decision, WEBHOOK_TRIGGER_SWITCH_NEEDS_FLOWS_USE_MESSAGE))
            );

    // Below the ⋮ button, right edges aligned; flips above when there is no room.
    protected readonly menuPositions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    ];

    ngOnInit(): void {
        this.linkedTriggerId = takeQueryParams(this.route, this.router, ['triggerId']).triggerId;
        this.loadTriggers();
        this.service.changed$.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => this.refresh());
    }

    retry(): void {
        this.loadTriggers();
    }

    private loadTriggers(): void {
        this.status.set(LoadingState.LOADING);
        this.service
            .list()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (triggers) => {
                    this.triggers.set(triggers);
                    this.status.set(LoadingState.LOADED);
                    this.openLinkedTrigger();
                },
                error: () => this.status.set(LoadingState.ERROR),
            });
    }

    /**
     * `?triggerId=` opens that trigger as its Edit button does, once, after the first load. A viewer without that button
     * gets the list only. An unknown id is ignored.
     */
    private openLinkedTrigger(): void {
        const triggerId = this.linkedTriggerId;
        this.linkedTriggerId = undefined;
        const trigger = this.triggers().find((candidate) => candidate.id === Number(triggerId));
        if (trigger && this.permissions.can(ResourceCode.Webhooks, ActionCode.Update)) this.onEdit(trigger);
    }

    private refresh(): void {
        this.service
            .list()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ next: (triggers) => this.triggers.set(triggers), error: () => {} });
    }

    onAdd(): void {
        this.openDialog(null);
    }

    onEdit(trigger: WebhookTriggerModel): void {
        if (this.isEditCheckPending()) return;
        if (trigger.id == null) {
            this.openDialog(trigger);
            return;
        }
        this.isEditCheckPending.set(true);
        this.editPermission
            .decideEdit(trigger.id)
            .pipe(
                finalize(() => this.isEditCheckPending.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((decision) => {
                if (decision === 'edit') this.openDialog(trigger);
                else if (decision === 'view') this.openDialog(trigger, true);
                else if (decision === 'gone') this.refresh();
            });
    }

    private openDialog(trigger: WebhookTriggerModel | null, readonly = false): void {
        this.dialog
            .open<WebhookTriggerModel | null, WebhookTriggerDialogData>(WebhookTriggerDialogComponent, {
                disableClose: true,
                ariaLabelledBy: WEBHOOK_TRIGGER_DIALOG_TITLE_ID,
                data: { trigger, readonly },
            })
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((saved) => {
                if (saved) this.refresh();
            });
    }

    /**
     * The menu item closes the menu itself once this returns, focusing its trigger; the details
     * dialog has already recorded the focused menu item by then, so it is told to close back to
     * the ⋮ button instead.
     */
    protected onViewDetails(trigger: WebhookTriggerModel, menuTriggerButton: HTMLElement): void {
        this.authorshipDetailsDialog.open(
            'Webhook Trigger Details',
            this.toAuthorshipSource(trigger),
            menuTriggerButton
        );
    }

    /**
     * Escape must close only the menu, not the Configure Models dialog under it: CdkMenu lets
     * Escape bubble on to the overlay keyboard dispatcher after destroying the menu view, so the
     * focused item intercepts it first and closes the menu the way CdkMenu would.
     */
    protected onMenuItemEscape(event: Event, menuTrigger: CdkMenuTrigger, menuTriggerButton: HTMLElement): void {
        event.stopPropagation();
        menuTrigger.close();
        menuTriggerButton.focus();
    }

    /**
     * Shows a trigger a card action changed (its old URL stopped, or switched online or offline) at once; the service's
     * change notice then reloads the list as for any edit.
     */
    protected onTriggerChanged(updated: WebhookTriggerModel): void {
        this.triggers.update((list) => list.map((trigger) => (trigger.id === updated.id ? updated : trigger)));
    }

    private toCardActionDecision(decision: WebhookTriggerEditDecision, refusedReason: string): CardActionDecision {
        switch (decision) {
            case 'edit':
                return { allowed: true };
            case 'view':
                return { allowed: false, reason: refusedReason };
            case 'gone':
                this.refresh();
                return { allowed: false, reason: null };
            case 'explained':
                return { allowed: false, reason: null };
        }
    }

    onDelete(trigger: WebhookTriggerModel): void {
        if (trigger.id == null) return;
        const id = trigger.id;
        this.confirmationDialogService
            .confirmMoveToRecycleBin(trigger.path, this.recycleBinSettings.retentionDays())
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result !== true) return;
                this.service
                    .delete(id)
                    .pipe(takeUntilDestroyed(this.destroyRef))
                    .subscribe({
                        next: () => {
                            this.triggers.update((list) => list.filter((t) => t.id !== id));
                            // The card took its focused Delete button along.
                            afterNextRender(() => this.addButton()?.focus(), { injector: this.injector });
                            this.toastService.success(
                                movedToRecycleBinMessage(1, 'webhook trigger', 'webhook triggers')
                            );
                        },
                        error: () => this.toastService.error('Failed to delete webhook trigger'),
                    });
            });
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    // The model doubles as a form value, so its authorship fields are optional; a trigger loaded
    // from the API always carries them. Any that are absent render as the dialog's "unknown".
    private toAuthorshipSource(trigger: WebhookTriggerModel): AuthorshipDetailsSource {
        return {
            created_by: trigger.created_by ?? null,
            created_at: trigger.created_at ?? null,
            last_edited_by: trigger.last_edited_by ?? null,
            last_edited_at: trigger.last_edited_at ?? null,
        };
    }
}
