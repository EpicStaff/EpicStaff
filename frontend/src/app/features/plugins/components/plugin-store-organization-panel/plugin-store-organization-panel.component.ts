import { DatePipe, formatDate } from '@angular/common';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    inject,
    Injector,
    input,
    linkedSignal,
    LOCALE_ID,
    output,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { ButtonComponent } from '@shared/components';
import { finalize, Observable } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { PLUGIN_STORE_URL } from '../../constants/plugin-store.constants';
import { PluginErrorCode } from '../../models/plugin-error.model';
import {
    PluginStoreInstalled,
    PluginStoreOrganization,
    PluginStoreOrganizationAction,
    PluginStoreOrganizationStatus,
    PluginStorePendingReason,
    PluginStoreRequestBlockedCode,
} from '../../models/plugin-store.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import {
    pluginStoreOrganizationStatusLabel,
    pluginStoreOrganizationStatusTone,
} from '../../utils/plugin-store-display.util';
import { PluginBadgeComponent } from '../plugin-badge/plugin-badge.component';
import { PluginStoreAddDialogKind } from '../plugin-store-add-dialog/plugin-store-add-dialog.component';

/** A button of the panel: one per action the server allows the caller. */
interface OrganizationActionButton {
    action: PluginStoreOrganizationAction;
    label: string;
    type: 'primary' | 'outline-primary' | 'outline-danger';
}

const ACTION_BUTTONS: Readonly<Record<PluginStoreOrganizationAction, Omit<OrganizationActionButton, 'action'>>> = {
    add: { label: 'Add to organization…', type: 'primary' },
    resume: { label: 'Add back…', type: 'primary' },
    remove: { label: 'Remove from organization…', type: 'outline-danger' },
    request: { label: 'Request', type: 'outline-primary' },
};

const PENDING_TEXTS: Readonly<Record<PluginStorePendingReason, (version: string) => string>> = {
    upgrading: (version) => `Version ${version} is on its way`,
    upgrade_failed: (version) => `Moving to version ${version} failed — ask your SuperAdmin`,
    installs_automatically: (version) => `Version ${version} installs automatically on a coming sync`,
    awaiting_superadmin: (version) => `Version ${version} waits for your SuperAdmin`,
};

const REQUEST_BLOCKED_TEXTS: Readonly<Record<PluginStoreRequestBlockedCode, string>> = {
    email_unavailable: "Email isn't set up on this EpicStaff, so requests can't be sent; ask your SuperAdmin.",
    no_recipient: 'Your organization has no admin with an email address.',
};

/** Refusals that mean the panel shows something no longer true, so the page loads again to show what is. */
const STALE_CODES: ReadonlySet<PluginErrorCode> = new Set<PluginErrorCode>([
    'plugin_not_found',
    'plugin_not_running',
    'plugin_already_granted',
    'plugin_request_not_needed',
    'plugin_request_no_recipient',
    'plugin_request_email_unavailable',
    'plugin_request_too_soon',
]);

/**
 * The plugin in the organization worked in, on its Store page: its status with what it means now (being added, setup
 * failed, removed and until when its data is kept, suspended by a SuperAdmin, uninstalled, revoked by the source), a
 * newer version on its way, failed, installing by itself or waiting for a SuperAdmin, and exactly the actions the
 * server allows the caller (`organization.actions`):
 * Add to organization and Add back open the add dialog, Remove from organization opens the removal preview (the
 * SuperAdmin's suspend dialog, with the organization's endpoints), and Request asks first, then emails the
 * organization's admins. It says why the caller cannot add it (access beyond their role) or request it (no email
 * server, no admin with an email), and when they asked last. On a listing of a source the plugin is not installed from,
 * it links to the listing it is installed from instead. Renders nothing when it has nothing to say.
 *
 * The keyboard focus follows: Request moves it onto Send request, and once a request, a dialog or Cancel is done it
 * returns to the panel's heading, since the button that started it may be gone (the actions change). Switching the
 * organization worked in, or the plugin, drops a pending confirmation and the last refusal.
 *
 * The page merges `changed` into what it shows; `reloadRequested` asks it to load again after a refusal or a dismissed
 * dialog, since the plugin may have moved meanwhile. The market's text is shown as text.
 */
@Component({
    selector: 'app-plugin-store-organization-panel',
    imports: [ButtonComponent, DatePipe, PluginBadgeComponent, RouterLink],
    templateUrl: './plugin-store-organization-panel.component.html',
    styleUrl: './plugin-store-organization-panel.component.scss',
})
export class PluginStoreOrganizationPanelComponent {
    readonly identifier = input.required<string>();
    readonly pluginName = input.required<string>();
    /** The source of the listing the page shows. */
    readonly listingSource = input.required<{ id: number; name: string }>();
    readonly status = input.required<PluginStoreOrganizationStatus | null>();
    readonly organization = input.required<PluginStoreOrganization | null>();
    readonly installed = input.required<PluginStoreInstalled | null>();
    readonly changed = output<PluginStoreOrganization>();
    readonly reloadRequested = output<void>();

    private readonly heading = viewChild<ElementRef<HTMLElement>>('heading');
    private readonly sendRequestButton = viewChild<ButtonComponent>('sendRequestButton');

    /**
     * Keyed on the organization worked in and the plugin, not on the organization block: the page reloads that block
     * after a refusal, and the refusal must stay shown then.
     */
    private readonly context = computed(() => ({ orgId: this.activeOrgId(), identifier: this.identifier() }));
    protected readonly isConfirmingRequest = linkedSignal({ source: this.context, computation: () => false });
    protected readonly isRequesting = signal(false);
    /** The server's sentence for the last refused request; it says when the caller may ask again when it applies. */
    protected readonly requestRefusal = linkedSignal<unknown, string | null>({
        source: this.context,
        computation: () => null,
    });
    protected readonly badgeLabel = computed(() => pluginStoreOrganizationStatusLabel(this.status()));
    protected readonly badgeTone = computed(() => pluginStoreOrganizationStatusTone(this.status()));
    protected readonly stateNote = computed(() => {
        const organization = this.organization();
        return organization ? this.stateNoteOf(organization) : null;
    });
    /** The newer version and why it is pending, whatever the status: one the organization lacks may have one too. */
    protected readonly pendingNote = computed(() => {
        const organization = this.organization();
        const version = organization?.pending_version;
        const reason = organization?.pending_reason;
        return version && reason ? PENDING_TEXTS[reason](version) : null;
    });
    protected readonly revocationNote = computed(() => {
        const revocation = this.organization()?.revocation;
        if (!revocation) return null;
        const replacement = revocation.replacement_version
            ? ` Version ${revocation.replacement_version} replaces it.`
            : '';
        return `Revoked by ${this.listingSource().name}: ${revocation.reason}${replacement}`;
    });
    protected readonly addBlockedNote = computed(() => {
        const organization = this.organization();
        const blocked = organization?.add_blocked;
        if (!blocked) return null;
        const labels = new Map(
            (organization.installed_release?.access ?? []).map((entry) => [entry.resource_type, entry.resource_label])
        );
        const resources = blocked.resource_types.map((resourceType) => labels.get(resourceType) ?? resourceType);
        return `This plugin needs access your role doesn't have (${resources.join(', ')}); ask a SuperAdmin.`;
    });
    protected readonly requestBlockedNote = computed(() => {
        const blocked = this.organization()?.request_blocked;
        return blocked ? REQUEST_BLOCKED_TEXTS[blocked.code] : null;
    });
    protected readonly ownRequest = computed(() => this.organization()?.request ?? null);
    protected readonly actionButtons = computed<OrganizationActionButton[]>(() =>
        (this.organization()?.actions ?? [])
            .filter(isKnownAction)
            .map((action) => ({ action, ...ACTION_BUTTONS[action] }))
    );
    /**
     * Where the plugin is installed from, when that is another source than this listing's: the organization adds it,
     * or asks for it, from that listing.
     */
    protected readonly otherListing = computed(() => {
        const installed = this.installed();
        const sourceId = installed?.market_source_id ?? null;
        const isOtherSource = sourceId !== null && sourceId !== this.listingSource().id;
        if (this.status() !== 'unavailable' || !isOtherSource || installed?.state === 'uninstalling') return null;
        return {
            sourceName: installed?.market_source_name ?? 'another source',
            link: [PLUGIN_STORE_URL, sourceId, this.identifier()],
        };
    });
    protected readonly isShown = computed(() => this.organization() !== null || this.otherListing() !== null);
    /** The organization worked in, by name when the caller is a member of it. */
    protected readonly organizationName = computed(() => {
        const orgId = this.activeOrgId();
        const membership = this.profile
            .currentUserSignal()
            ?.memberships.find((candidate) => candidate.organization.id === orgId);
        return membership?.organization.name ?? 'your organization';
    });

    protected readonly titleId = 'plugin-store-organization-title';

    private readonly api = inject(PluginStoreApiService);
    private readonly dialogs = inject(PluginDialogsService);
    private readonly toast = inject(ToastService);
    private readonly profile = inject(ProfileService);
    private readonly activeOrgId = inject(ActiveOrgService).activeOrgId;
    private readonly locale = inject(LOCALE_ID);
    private readonly destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);
    /** One handler per action, so a new action does not build until it has one. */
    private readonly actionHandlers: Readonly<Record<PluginStoreOrganizationAction, () => void>> = {
        add: () => this.openAdd('add'),
        resume: () => this.openAdd('resume'),
        remove: () => this.openRemove(),
        request: () => this.startRequest(),
    };

    protected runAction(action: PluginStoreOrganizationAction): void {
        this.actionHandlers[action]();
    }

    protected cancelRequest(): void {
        this.isConfirmingRequest.set(false);
        this.focusHeading();
    }

    protected sendRequest(): void {
        if (this.isRequesting()) return;
        this.isRequesting.set(true);
        this.requestRefusal.set(null);
        const pluginName = this.pluginName();
        this.api
            .requestPlugin(this.identifier())
            .pipe(
                finalize(() => this.isRequesting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (organization) => {
                    this.isConfirmingRequest.set(false);
                    this.toast.success(
                        organization.request?.notified === false
                            ? `Your request for ${pluginName} is recorded.`
                            : `Your organization's admins were asked to add ${pluginName}.`
                    );
                    this.changed.emit(organization);
                    this.focusHeading();
                },
                error: (error: unknown) => {
                    const view = toPluginErrorView(error, "Couldn't send the request.");
                    this.requestRefusal.set(view.message);
                    this.isConfirmingRequest.set(false);
                    if (view.code !== null && STALE_CODES.has(view.code)) this.reloadRequested.emit();
                    this.focusHeading();
                },
            });
    }

    private startRequest(): void {
        this.requestRefusal.set(null);
        this.isConfirmingRequest.set(true);
        afterNextRender(() => this.sendRequestButton()?.focus(), { injector: this.injector });
    }

    /** Back to the heading, which stays while the panel shows, once the content under it has changed. */
    private focusHeading(): void {
        afterNextRender(() => this.heading()?.nativeElement.focus(), { injector: this.injector });
    }

    private openAdd(kind: PluginStoreAddDialogKind): void {
        const pluginName = this.pluginName();
        const organizationName = this.organizationName();
        this.afterDialog(
            this.dialogs.openAddToOrganization({
                kind,
                identifier: this.identifier(),
                pluginName,
                organizationName,
                release: this.organization()?.installed_release ?? null,
            }),
            (organization) =>
                organization.grant?.state === 'granting'
                    ? `${pluginName} is being added to ${organizationName}.`
                    : `${pluginName} is in ${organizationName}.`
        );
    }

    private openRemove(): void {
        const pluginName = this.pluginName();
        const organizationName = this.organizationName();
        const identifier = this.identifier();
        this.afterDialog(
            this.dialogs.openSuspend({
                kind: 'remove',
                pluginName,
                organizationName,
                loadPreview: () => this.api.organizationRemovalPreview(identifier),
                suspend: () => this.api.removeFromOrganization(identifier),
            }),
            () => `${pluginName} is removed from ${organizationName}.`
        );
    }

    /**
     * A dialog that went through hands its answer to the page; a dismissed one asks for a reload, as it may have been
     * refused. Either way the focus returns to the heading.
     */
    private afterDialog(
        closed: Observable<PluginStoreOrganization | undefined>,
        successMessage: (organization: PluginStoreOrganization) => string
    ): void {
        closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((organization) => {
            if (organization) {
                this.toast.success(successMessage(organization));
                this.changed.emit(organization);
            } else {
                this.reloadRequested.emit();
            }
            this.focusHeading();
        });
    }

    private stateNoteOf(organization: PluginStoreOrganization): string | null {
        const grant = organization.grant;
        switch (grant?.state) {
            case 'granting':
                return 'Being added…';
            case 'install_failed':
                return 'Setup failed — ask your SuperAdmin';
            case 'purging':
                return 'Deleting data';
            case 'suspended':
                switch (grant.suspension_cause) {
                    case 'organization':
                        return grant.purge_after
                            ? `Removed — data kept until ${formatDate(grant.purge_after, 'mediumDate', this.locale)}`
                            : 'Removed';
                    case 'grant':
                        return 'Suspended by a SuperAdmin';
                    case 'uninstall':
                        return 'Plugin uninstalled';
                    default:
                        return null;
                }
            default:
                return null;
        }
    }
}

function isKnownAction(action: string): action is PluginStoreOrganizationAction {
    return Object.hasOwn(ACTION_BUTTONS, action);
}
