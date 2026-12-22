import { CdkTrapFocus } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { PortalModule } from '@angular/cdk/portal';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { NgTemplateOutlet } from '@angular/common';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    inject,
    Injector,
    input,
    linkedSignal,
    output,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActivatedRoute, NavigationEnd, Router, RouterLink } from '@angular/router';
import { AppSvgIconComponent, SidebarToggleButtonComponent, UserAvatarComponent } from '@shared/components';
import { ClickOutsideDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { afterNavigationRender, isPlainPrimaryClick } from '@shared/utils';
import { filter, map } from 'rxjs/operators';

import { GuidedTourService } from '../../../core/guided-tour';
import { AppNavigationDrawerService } from '../../../core/services/app-navigation-drawer.service';
import { TransferJobsStoreService } from '../../../core/services/transfer-jobs-store.service';
import { VersionLabelComponent } from '../../../features/about/components/version-label/version-label.component';
import { SystemInfoService } from '../../../features/about/services/system-info.service';
import { auditTabsFor } from '../../../features/audit/guards/audit-domain-enabled.guard';
import { ChatInboxStreamService } from '../../../features/chat/services/chat-inbox-stream.service';
import { CREATE_AGENT_TOUR_ANCHORS } from '../../../features/create-agent-tour/create-agent-tour-anchors';
import { CREATE_FLOW_TOUR_ANCHORS } from '../../../features/create-flow-tour/create-flow-tour-anchors';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../features/create-knowledge-tour/create-knowledge-tour-anchors';
import {
    CREATE_TOOL_TOUR_ANCHORS,
    CREATE_TOOL_TOUR_KEY,
} from '../../../features/create-tool-tour/create-tool-tour-anchors';
import { AppsListComponent } from '../../../features/plugins/components/apps-list/apps-list.component';
import { PluginIconComponent } from '../../../features/plugins/components/plugin-icon/plugin-icon.component';
import { PluginMenuIconComponent } from '../../../features/plugins/components/plugin-menu-icon/plugin-menu-icon.component';
import { PLUGIN_STORE_URL } from '../../../features/plugins/constants/plugin-store.constants';
import { AppNavigationService, MANAGE_APPS_URL } from '../../../features/plugins/services/app-navigation.service';
import { QUICK_START_TOUR_ANCHORS } from '../../../features/quick-start-tour/quick-start-tour-anchors';
import { visibleRecycleBinTabs } from '../../../features/recycle-bin/utils/visible-recycle-bin-tabs.util';
import { OrgAvatarComponent } from '../../../features/role-base-access/components/org-avatar/org-avatar.component';
import { UserMenuComponent } from '../../../features/role-base-access/components/user-sidebar-menu/user-menu.component';
import { TransferJobsPanelComponent } from '../../../features/transfer-jobs/components/transfer-jobs-panel/transfer-jobs-panel.component';
import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { EasterEggTriggerService } from '../../../services/easter-egg-trigger.service';
import { RoleDisplayNamePipe } from '../../../shared/pipes/role-display-name.pipe';
import { isMainSidenavExpanded } from '../main-sidenav-width';
import { HelpMenuComponent } from './help-menu/help-menu.component';
import { LogoMarkComponent } from './logo-mark/logo-mark.component';

interface NavItem {
    id: string;
    routeLink?: string;
    /** URL path prefixes that highlight this item: its own section plus pages that belong to it
     *  but live outside its route tree (e.g. flow sessions under Flows). */
    activePaths?: string[];
    icon?: string;
    label: string;
    /** Function (not boolean) so signal reads inside happen at template-eval time.
     *  Ensures the sidebar refreshes when active-org permissions reload after an org switch. */
    isPermitted: () => boolean;
    /** Live counter rendered as a pill on the icon; read at template-eval time like `isPermitted`. */
    badge?: () => number;
    /** Where the badge itself leads, as its own link next to the item's; without it the badge is only a label. */
    badgeLink?: string;
    /** The badge link's accessible name for a count. */
    badgeLabel?: (count: number) => string;
    action?: () => void;
    /** Draws a divider above the item, separating it from the group before it. */
    separatedAbove?: boolean;
}

/**
 * The lists the sidebar opens: the apps, from the Apps row in EpicStaff and from the app switcher in an app, the
 * user's exports and imports, and the guides, from the Help row.
 */
type SidenavListKind = 'apps' | 'switcher' | 'help' | 'jobs';

// To the right of the sidebar, level with the row (its `<li>` spans the sidebar), or rising from the row's bottom when
// there is no room below.
const RIGHT_OF_ROW: ConnectedPosition[] = [
    { originX: 'end', originY: 'top', overlayX: 'start', overlayY: 'top', offsetX: 8 },
    { originX: 'end', originY: 'bottom', overlayX: 'start', overlayY: 'bottom', offsetX: 8 },
];

const BACK_TO_EPICSTAFF_LABEL = 'Back to EpicStaff';
const JOBS_LABEL = 'Exports and imports';

const PAGE_STEP_BY_CODE: Partial<Record<'ArrowUp' | 'ArrowDown', 1 | -1>> = { ArrowUp: -1, ArrowDown: 1 };

function isPlainAltChord(event: KeyboardEvent): boolean {
    return event.altKey && !event.ctrlKey && !event.shiftKey && !event.metaKey && !event.repeat;
}

/**
 * The target is in an overlay: its pane, or the backdrop behind it. The CDK already keeps a click in a popover's own pane
 * from reaching that popover's outside-click handler, so any overlay found here is another one.
 */
function isInOverlay(target: EventTarget | null): boolean {
    return target instanceof Element && target.closest('.cdk-overlay-pane, .cdk-overlay-backdrop') !== null;
}

function isEditableTarget(element: Element): boolean {
    return !!element.closest(
        'input, textarea, select, [contenteditable]:not([contenteditable="false"]), .monaco-editor, .native-edit-context'
    );
}

@Component({
    selector: 'app-left-sidebar',
    imports: [
        RouterLink,
        MatTooltip,
        OverlayModule,
        PortalModule,
        UserMenuComponent,
        AppSvgIconComponent,
        UserAvatarComponent,
        OrgAvatarComponent,
        ClickOutsideDirective,
        SidebarToggleButtonComponent,
        PluginIconComponent,
        PluginMenuIconComponent,
        AppsListComponent,
        HelpMenuComponent,
        LogoMarkComponent,
        VersionLabelComponent,
        TransferJobsPanelComponent,
        CdkTrapFocus,
        CdkScrollable,
        NgTemplateOutlet,
        TooltipOnOverflowDirective,
        RoleDisplayNamePipe,
    ],
    templateUrl: './sidenav.component.html',
    styleUrls: ['./sidenav.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: { '(document:keydown)': 'onDocumentKeydown($event)' },
})
export class LeftSidebarComponent {
    /** Current sidebar width in px, owned by the main layout; collapsed vs expanded is derived from it. */
    public readonly width = input.required<number>();
    /** The sidebar is the phone drawer, opened over the page: a list opens inline, under its row. */
    public readonly inDrawer = input(false);
    /** The open/close control was used; the owner of the width decides the new one. */
    public readonly expandedToggle = output<void>();

    /** The open popover's focus trap: Apps, the app switcher, Help or Jobs. At most one popover is open at a time. */
    private readonly popoverFocusTrap = viewChild('popoverTrap', { read: CdkTrapFocus });

    // Declared ahead of the state, whose initializers read the apps through it.
    private readonly appNavigation = inject(AppNavigationService);

    /** Expanded rows show their labels next to their icons; collapsed, only the icons. */
    protected readonly isExpanded = computed(() => isMainSidenavExpanded(this.width()));
    protected readonly sidebarToggleLabel = computed(() => (this.isExpanded() ? 'Close sidebar' : 'Open sidebar'));

    /** The app the address shows (its identifier and page), or `null` on EpicStaff's own pages. */
    protected readonly appContext = computed(() => {
        const context = this.appNavigation.context();
        return context.kind === 'app' ? context : null;
    });
    protected readonly apps = this.appNavigation.apps;
    protected readonly isAppsListLoaded = this.appNavigation.isAppsListLoaded;
    protected readonly currentApp = this.appNavigation.currentApp;
    /** An app missing from the list (not granted here, or gone) shows its identifier. */
    protected readonly currentAppName = computed(() => this.currentApp()?.name ?? this.appContext()?.identifier ?? '');
    protected readonly switcherLabel = computed(() => `${this.currentAppName()}, switch app`);
    protected readonly menu = this.appNavigation.menu;
    protected readonly activeMenuItem = this.appNavigation.activeMenuItem;
    protected readonly activeMenuItemAriaCurrent = this.appNavigation.activeMenuItemAriaCurrent;
    protected readonly returnUrl = this.appNavigation.returnUrl;
    protected readonly currentHref = this.appNavigation.currentHref;
    protected readonly canManageApps = this.appNavigation.canManageApps;
    protected readonly hasNewApps = this.appNavigation.hasNewApps;
    protected readonly appsRowLabel = computed(() => (this.hasNewApps() ? 'Apps, new apps available' : 'Apps'));
    /** A drawer wide enough for names lists apps under their row; a rail, in or out of the drawer, opens a popover. */
    protected readonly listsInline = computed(() => this.inDrawer() && this.isExpanded());
    /** Help holds only the tours for now: without one there is nothing to show. Hidden in an app, like Settings. */
    protected readonly showsHelp = computed(
        () => !this.appContext() && this.guidedTourService.replayableTours().length > 0
    );
    /** Closed when the page changes, when the sidebar changes its width or its place, and when Help comes or goes. */
    protected readonly openList = linkedSignal<unknown, SidenavListKind | null>({
        source: () => [this.currentPath(), this.isExpanded(), this.inDrawer(), this.showsHelp()],
        computation: () => null,
    });
    /**
     * The user's exports and imports still queued or running: a dot on the jobs row shows there are some, whether its
     * list is open or not, and the row's name says how many.
     */
    protected readonly unfinishedJobsCount = inject(TransferJobsStoreService).unfinishedCount;
    /** Names the jobs row when collapsed, and is its tooltip, with what is still in progress. */
    protected readonly jobsRowLabel = computed(() => {
        const count = this.unfinishedJobsCount();
        return count > 0 ? `${JOBS_LABEL}, ${count} in progress` : JOBS_LABEL;
    });
    /**
     * The running build; the version row is shown only once it is known, so a request in flight or failed leaves no
     * empty list item (with its negative margins) under the account row.
     */
    protected readonly systemInfo = inject(SystemInfoService).systemInfo;
    /** The apps that were new when the open list opened: they keep their tag while it stays open. */
    protected readonly newAppTags = signal<ReadonlySet<string>>(new Set());

    private currentUserService = inject(ProfileService);
    private destroyRef = inject(DestroyRef);
    private readonly easterEggTrigger = inject(EasterEggTriggerService);

    public readonly topNavItems: NavItem[];
    public bottomNavItems: NavItem[];
    public recycleBinNavItem: NavItem;
    /** Shown next to the logo when expanded; names the logo image when collapsed. */
    protected readonly productName = 'EpicStaff';

    public user = this.currentUserService.currentUserSignal;
    public isUserMenuOpen = signal<boolean>(false);
    protected readonly quickStartTourAnchors = QUICK_START_TOUR_ANCHORS;
    protected readonly createFlowTourAnchors = CREATE_FLOW_TOUR_ANCHORS;
    protected readonly createKnowledgeTourAnchors = CREATE_KNOWLEDGE_TOUR_ANCHORS;
    /** Two tours point at the Agents row; an element holds one anchor, so it follows the tour that runs. */
    protected readonly agentsNavTourAnchor = computed(() =>
        this.guidedTourService.activeTour()?.key === CREATE_TOOL_TOUR_KEY
            ? CREATE_TOOL_TOUR_ANCHORS.sidenavAgents
            : CREATE_AGENT_TOUR_ANCHORS.sidenavAgents
    );
    protected readonly backToEpicStaffLabel = BACK_TO_EPICSTAFF_LABEL;
    protected readonly jobsLabel = JOBS_LABEL;
    /** Names the account row when collapsed, and is its tooltip. */
    protected readonly accountTooltip = 'Account';
    protected readonly manageAppsUrl = MANAGE_APPS_URL;
    protected readonly pluginStoreUrl = PLUGIN_STORE_URL;
    protected readonly popoverPositions = RIGHT_OF_ROW;

    private router = inject(Router);
    private currentPath = toSignal(
        this.router.events.pipe(
            filter((e): e is NavigationEnd => e instanceof NavigationEnd),
            map(() => this.readCurrentPath())
        ),
        { initialValue: this.readCurrentPath() }
    );

    /**
     * The inbox stream follows the signed-in user, the active org and the `chats:read` permission; it stops with the
     * layout (logout).
     */
    private readonly chatStreamEffect = effect(() => {
        const orgId = this.activeOrgService.activeOrgId();
        const userId = this.user()?.id;
        const permitted =
            this.configService.isChatEnabled && this.permissionService.can(ResourceCode.Chats, ActionCode.Read);
        untracked(() =>
            permitted && orgId && userId ? this.chatInboxStream.start(orgId, userId) : this.chatInboxStream.stop()
        );
    });

    /** Administration and My Profile are reached from the account menu, so their pages highlight its row. */
    protected readonly isAccountRoute = computed(() =>
        ['/workspace', '/dashboard', '/profile'].some(
            (prefix) => this.currentPath() === prefix || this.currentPath().startsWith(`${prefix}/`)
        )
    );

    /** Named next to the heading of an apps popover. */
    protected readonly organizationName = computed(() => this.activeMembership()?.organization.name ?? null);

    /** The account row shows the organization the user is working in. */
    protected readonly activeMembership = computed(() => {
        const user = this.user();
        if (!user) return null;
        const orgId = this.activeOrgService.activeOrgId();
        return user.memberships.find((membership) => membership.organization.id === orgId) ?? null;
    });

    /** Same fallback as the user menu header: the display name, or the email when there is none. */
    protected readonly accountLabel = computed(() => {
        const user = this.user();
        return user ? user.display_name || user.email : '';
    });

    private readonly activeOrgService = inject(ActiveOrgService);
    private readonly configService = inject(ConfigService);
    private readonly permissionService = inject(PermissionsService);
    private readonly chatInboxStream = inject(ChatInboxStreamService);
    private readonly guidedTourService = inject(GuidedTourService);
    private readonly navigationDrawer = inject(AppNavigationDrawerService);
    private readonly injector = inject(Injector);
    private readonly dialog = inject(Dialog);
    private readonly activatedRoute = inject(ActivatedRoute);
    private readonly workspaceNavItem: NavItem = {
        id: 'workspace',
        routeLink: 'workspace',
        label: 'Administration',
        isPermitted: () => this.activeMembership() !== null && this.permissionService.canAccessWorkspace(),
    };
    private readonly dashboardNavItem: NavItem = {
        id: 'dashboard',
        routeLink: 'dashboard',
        label: 'Dashboard',
        isPermitted: () => this.permissionService.canOpenDashboard(),
    };
    private readonly profileNavItem: NavItem = {
        id: 'profile',
        routeLink: 'profile',
        label: 'Profile',
        isPermitted: () => this.user() !== null,
    };

    constructor() {
        inject(SystemInfoService).load();
        this.destroyRef.onDestroy(() => this.chatInboxStream.stop());
        this.topNavItems = [
            {
                id: 'agents',
                routeLink: 'agents',
                activePaths: ['/agents'],
                icon: 'agents',
                label: 'Agents',
                isPermitted: () => this.permissionService.can(ResourceCode.Agents, ActionCode.Read),
            },
            {
                id: 'tools',
                // The Agents page shows only its tools to someone who may not read agents; everyone else finds them there
                // through the Agents item.
                routeLink: 'agents',
                activePaths: ['/agents'],
                icon: 'tools',
                label: 'Tools',
                isPermitted: () =>
                    !this.permissionService.can(ResourceCode.Agents, ActionCode.Read) &&
                    this.permissionService.can(ResourceCode.Tools, ActionCode.Read),
            },
            {
                id: 'venvs',
                routeLink: 'venvs',
                activePaths: ['/venvs'],
                icon: 'python',
                label: 'Virtual Environments',
                isPermitted: () => this.permissionService.can(ResourceCode.Venvs, ActionCode.Read),
            },
            {
                id: 'files',
                routeLink: 'storage',
                activePaths: ['/storage'],
                icon: 'sources',
                label: 'Storage',
                isPermitted: () => this.permissionService.resolveStorageTab() !== null,
            },
            {
                id: 'flows',
                routeLink: 'flows',
                activePaths: ['/flows', '/sessions', '/approvals', '/graph'],
                icon: 'flows',
                label: 'Flows',
                isPermitted: () => this.permissionService.can(ResourceCode.Flows, ActionCode.Read),
            },
            {
                // Listed approvers need no flow permission; with it, the Flows page links to Approvals instead.
                id: 'approvals',
                routeLink: 'approvals',
                activePaths: ['/approvals'],
                icon: 'list-check',
                label: 'Approvals',
                isPermitted: () => !this.permissionService.can(ResourceCode.Flows, ActionCode.Read),
            },
            {
                id: 'chats',
                routeLink: 'chats',
                activePaths: ['/chats'],
                icon: 'chats',
                isPermitted: () => this.configService.isRealtimeEnabled,
                label: 'Agent Chats',
            },
            {
                id: 'chat',
                routeLink: 'chat-bindings',
                activePaths: ['/chat-bindings'],
                icon: 'messages',
                label: 'Conversations',
                isPermitted: () =>
                    this.configService.isChatEnabled && this.permissionService.can(ResourceCode.Chats, ActionCode.Read),
                badge: () => this.chatInboxStream.waitingCount(),
                badgeLink: '/chat-bindings/all',
                badgeLabel: (count) => `Conversations inbox: ${count} waiting for a person`,
            },
            {
                id: 'audit',
                routeLink: 'audit',
                activePaths: ['/audit'],
                icon: 'audit',
                label: 'Audit',
                isPermitted: () => auditTabsFor(this.configService, this.permissionService).length > 0,
                separatedAbove: true,
            },
        ];

        this.bottomNavItems = [];
        this.bottomNavItems.push({
            id: 'settings',
            routeLink: 'settings',
            activePaths: ['/settings'],
            icon: 'settings',
            label: 'Settings',
            isPermitted: () => this.permissionService.canOpenConfigureModelsDialog(),
        });

        // Hidden when no bin tab is readable, the same rule as Files. No `icon`: that names a sprite icon,
        // and the template draws Tabler's outline trash instead (the sprite's trash is solid).
        this.recycleBinNavItem = {
            id: 'recycle-bin',
            routeLink: 'recycle-bin',
            activePaths: ['/recycle-bin'],
            label: 'Recycle Bin',
            isPermitted: () =>
                visibleRecycleBinTabs(
                    (resource, action) => this.permissionService.can(resource, action),
                    this.configService.isRealtimeEnabled
                ).length > 0,
        };
    }

    public onLogoClick(): void {
        this.easterEggTrigger.registerLogoClick();
    }

    public closeUserMenu(): void {
        this.isUserMenuOpen.set(false);
    }

    /** Escape closes the open account menu (its focus trap hands the focus back to the row), and only that. */
    protected closeUserMenuOnEscape(event: Event): void {
        if (!this.isUserMenuOpen()) return;
        event.stopPropagation();
        this.closeUserMenu();
    }

    public toggleUserMenu(event: MouseEvent): void {
        event.stopPropagation();
        this.isUserMenuOpen.update((prev) => !prev);
    }

    /** Opens a list, or closes it when it is open. Opening an apps list marks every app in it as seen. */
    protected toggleList(kind: SidenavListKind): void {
        if (this.openList() === kind) {
            this.closeLists();
            return;
        }
        if (kind === 'apps' || kind === 'switcher') this.newAppTags.set(this.appNavigation.acknowledgeNewApps());
        this.openList.set(kind);
    }

    protected closeLists(): void {
        this.openList.set(null);
    }

    /**
     * A tour runs on the page, so the list and the drawer over the page close first. The tour starts after the render
     * that closes them, so its first step takes the focus last. In the drawer, closing it gives the focus back to the
     * control that opened the drawer, and the tour returns it there when it ends. Elsewhere the focus goes to Help, for
     * the tour to return it to: the guide that held it closes with the list.
     */
    protected onTourChosen(tourKey: string, helpRow: HTMLElement): void {
        const isDrawerOpen = this.navigationDrawer.isOpen();
        this.closeLists();
        if (isDrawerOpen) {
            this.navigationDrawer.close();
        } else {
            helpRow.focus();
        }
        // Registered after close(), so the drawer's own focus return (registered the same way) runs first, with a
        // navigation in progress too: callbacks of one render run in the order they were registered.
        afterNavigationRender(this.router, this.injector, () => void this.guidedTourService.start(tourKey));
    }

    /**
     * A safeguard for a popover that goes away while its list still reads as open (Escape and an outside click close
     * the list first). It closes only its own list: when another list opened in its place (Apps and Help switch in one
     * click), that one stays open.
     */
    protected onPopoverDetach(kind: SidenavListKind): void {
        if (this.openList() === kind) this.closeLists();
    }

    /**
     * A click on the page closes the popover. A click in another overlay does not: that one is over the popover — a
     * dialog it opened, such as the Clear all confirmation of the jobs list, or that dialog's backdrop — and answering it
     * leaves the popover where it was.
     */
    protected onPopoverOutsideClick(event: MouseEvent): void {
        if (isInOverlay(event.target)) return;
        this.closeLists();
    }

    /** Escape closes the popover and hands the focus back to the row it opened from. */
    protected onPopoverKeydown(event: KeyboardEvent, row: HTMLElement): void {
        if (event.key !== 'Escape') return;
        this.closeLists();
        row.focus();
    }

    /** A popover takes the focus on its search field when it has one, else on its first item. */
    protected focusOpenedPopover(): void {
        afterNextRender(() => this.popoverFocusTrap()?.focusTrap.focusFirstTabbableElement(), {
            injector: this.injector,
        });
    }

    /** A link under an apps list closes it, unless it opens elsewhere (a new tab). */
    protected onListFooterLinkClick(event: MouseEvent): void {
        if (isPlainPrimaryClick(event)) this.closeLists();
    }

    public handleItemClick(item: NavItem, event: MouseEvent): void {
        if (item.action) {
            event.preventDefault();
            item.action();
        }
    }

    /** Alt+Up/Down steps through EpicStaff's pages; an app's own menu has no such shortcut. */
    protected onDocumentKeydown(event: KeyboardEvent): void {
        if (event.defaultPrevented || this.appContext() !== null) return;
        const step = PAGE_STEP_BY_CODE[event.code as keyof typeof PAGE_STEP_BY_CODE];
        if (step === undefined || !isPlainAltChord(event) || this.dialog.openDialogs.length > 0) return;
        if (event.target instanceof Element && isEditableTarget(event.target)) return;

        const nextItem = this.findSteppedItem(step);
        if (!nextItem?.routeLink) return;

        event.preventDefault();
        this.closeUserMenu();
        void this.router.navigate([nextItem.routeLink], { relativeTo: this.activatedRoute });
    }

    public isItemActive(item: NavItem): boolean {
        return this.matchesCurrentPath(item.activePaths ?? []);
    }

    public badgeCount(item: NavItem): number {
        return item.badge?.() ?? 0;
    }

    public resolveRouteLink(item: NavItem): string | null {
        return item.routeLink ?? null;
    }

    private findSteppedItem(step: number): NavItem | null {
        const visibleItems = [
            this.workspaceNavItem,
            this.dashboardNavItem,
            ...this.topNavItems,
            this.recycleBinNavItem,
            ...this.bottomNavItems,
            this.profileNavItem,
        ].filter((item) => item.isPermitted());
        const currentIndex = visibleItems.findIndex((item) => this.isCurrentPage(item));
        if (currentIndex === -1) {
            return (step > 0 ? visibleItems[0] : visibleItems[visibleItems.length - 1]) ?? null;
        }
        return visibleItems[currentIndex + step] ?? null;
    }

    private isCurrentPage(item: NavItem): boolean {
        const ownPaths = item.routeLink ? [`/${item.routeLink}`] : [];
        return this.matchesCurrentPath(item.activePaths ?? ownPaths);
    }

    private matchesCurrentPath(prefixes: string[]): boolean {
        const path = this.currentPath();
        return prefixes.some((prefix) => path === prefix || path.startsWith(`${prefix}/`));
    }

    private readCurrentPath(): string {
        return this.router.url.split(/[?#;]/)[0];
    }
}
