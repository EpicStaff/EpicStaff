import { InteractivityChecker } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, getDebugNode, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import { GetMeResponse, ResourceCode } from '@shared/models';
import type { Mock } from 'vitest';

import { GuidedTourService, tourAnchorSelector, type TourDefinition } from '../../../core/guided-tour';
import { TransferJobStatus } from '../../../core/models/transfer-job.model';
import { AppNavigationDrawerService } from '../../../core/services/app-navigation-drawer.service';
import { AboutDialogComponent } from '../../../features/about/components/about-dialog/about-dialog.component';
import { SystemInfo } from '../../../features/about/models/system-info.model';
import { ChatInboxStreamService } from '../../../features/chat/services/chat-inbox-stream.service';
import { CREATE_AGENT_TOUR_ANCHORS } from '../../../features/create-agent-tour/create-agent-tour-anchors';
import { CREATE_FLOW_TOUR_ANCHORS } from '../../../features/create-flow-tour/create-flow-tour-anchors';
import { AvailablePlugin } from '../../../features/plugins/models/available-plugin.model';
import { AppReturnUrlService } from '../../../features/plugins/services/app-return-url.service';
import { AvailablePluginsStorageService } from '../../../features/plugins/services/available-plugins-storage.service';
import {
    buildAvailablePlugin,
    buildAvailablePluginNavigationItem,
} from '../../../features/plugins/testing/plugin-fixtures';
import { QUICK_START_TOUR_ANCHORS } from '../../../features/quick-start-tour/quick-start-tour-anchors';
import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { LeftSidebarComponent } from './sidenav.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const COLLAPSED_WIDTH = 60;
const EXPANDED_WIDTH = 240;
const ORG_NAME = 'Acme Research and Development Group';
const DISPLAY_NAME = 'Jane Doe';
const WAITING_COUNT = 4;

const USER = {
    id: 7,
    email: 'jane@example.com',
    display_name: DISPLAY_NAME,
    avatar_url: null,
    memberships: [{ organization: { id: 1, name: ORG_NAME }, role: { name: 'Admin' } }],
} as unknown as GetMeResponse;

const WEATHER = buildAvailablePlugin();
const ATLAS = buildAvailablePlugin({
    identifier: 'atlas',
    name: 'Atlas',
    description: 'Maps of everything',
    icon_url: '/api/plugin-public/atlas/icon/?v=2.0.0',
    frame_origin: 'https://atlas.plugins.example.com',
    navigation: [
        buildAvailablePluginNavigationItem({
            label: 'Overview',
            path: '/',
            icon_url: '/api/plugin-public/atlas/icons/overview.svg/?v=2.0.0',
        }),
        buildAvailablePluginNavigationItem({
            label: 'Projects',
            path: '/projects',
            icon_url: '/api/plugin-public/atlas/icons/projects.svg/?v=2.0.0',
        }),
        buildAvailablePluginNavigationItem({
            label: 'Reports',
            path: '/reports',
            icon_url: '/api/plugin-public/atlas/icons/reports.svg/?v=2.0.0',
        }),
    ],
});
/** The fixed top items this setup shows, in order (Audit is off). */
const STATIC_TOP_LABELS = [
    'Agents',
    'Tools',
    'Virtual Environments',
    'Storage',
    'Flows',
    'Agent Chats',
    'Conversations',
];

function tour(key: string, label: string, icon: string): TourDefinition {
    return { key, label, icon, autoStart: 'manual', isAvailable: () => true, steps: [] };
}

const QUICK_START_TOUR = tour('quick-start', 'Quick Start Tour', 'help');
const CREATE_AGENT_TOUR = tour('create-agent', 'Create Your First Agent', 'agents');

/** Everything counts as on screen: jsdom lays nothing out, so the focus trap would find nothing to focus. */
class LaidOutInteractivityChecker extends InteractivityChecker {
    override isVisible(): boolean {
        return true;
    }
}

describe('LeftSidebarComponent', () => {
    let fixture: ComponentFixture<LeftSidebarComponent>;
    let element: HTMLElement;
    let activeOrgId: WritableSignal<number | null>;
    /** What the storage holds: the plugins available in the active organization, sorted by name. */
    let availablePlugins: WritableSignal<AvailablePlugin[]>;
    /** The organization the held list belongs to (`null` before one landed). */
    let loadedOrgId: WritableSignal<number | null>;
    let isSuperadmin: boolean;
    /** The tours the user can take now: none unless a test gives some. */
    let tours: WritableSignal<readonly TourDefinition[]>;
    let startTour: Mock<(key: string) => Promise<void>>;

    beforeEach(() => {
        // jsdom has no ResizeObserver; the overflow tooltips on the account labels need one.
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        activeOrgId = signal<number | null>(1);
        availablePlugins = signal<AvailablePlugin[]>([]);
        loadedOrgId = signal<number | null>(null);
        isSuperadmin = false;
        tours = signal<readonly TourDefinition[]>([]);
        startTour = vi.fn<(key: string) => Promise<void>>().mockResolvedValue(undefined);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: AvailablePluginsStorageService, useValue: { plugins: availablePlugins, loadedOrgId } },
                { provide: InteractivityChecker, useClass: LaidOutInteractivityChecker },
                provideRouter([
                    { path: 'workspace', children: [] },
                    { path: '**', children: [] },
                ]),
                { provide: ProfileService, useValue: { currentUserSignal: signal(USER) } },
                { provide: ActiveOrgService, useValue: { activeOrgId } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: () => true,
                        resolveStorageTab: () => 'files',
                        canOpenConfigureModelsDialog: () => true,
                        canAccessWorkspace: () => true,
                        resolveDefaultRoute: () => '/agents',
                        get isSuperadmin(): boolean {
                            return isSuperadmin;
                        },
                    },
                },
                // The Help row lists the tours and starts the one picked.
                { provide: GuidedTourService, useValue: { replayableTours: tours, start: startTour } },
                {
                    provide: ConfigService,
                    useValue: {
                        apiUrl: '/api/',
                        isSessionAuditEnabled: false,
                        isUserAuditEnabled: false,
                        isChatEnabled: true,
                        isPluginsEnabled: true,
                    },
                },
                {
                    provide: ChatInboxStreamService,
                    useValue: { waitingCount: signal(WAITING_COUNT), start: vi.fn(), stop: vi.fn() },
                },
            ],
        });

        fixture = TestBed.createComponent(LeftSidebarComponent);
        element = fixture.nativeElement as HTMLElement;
    });

    afterEach(() => {
        localStorage.clear();
        sessionStorage.clear();
    });

    function render(width: number): void {
        fixture.componentRef.setInput('width', width);
        fixture.detectChanges();
    }

    function navLink(label: string): HTMLElement | undefined {
        return Array.from(element.querySelectorAll<HTMLElement>('.sidenav-nav-link')).find(
            (link) =>
                link.getAttribute('aria-label') === label ||
                link.querySelector('.sidenav-row-label')?.textContent?.trim() === label
        );
    }

    function labelTexts(): string[] {
        return Array.from(element.querySelectorAll('.sidenav-row-label')).map((label) => label.textContent!.trim());
    }

    /** The tooltips the rows show on hover or focus: the enabled ones. */
    function tooltipTexts(): string[] {
        return fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .map((host) => host.injector.get(MatTooltip))
            .filter((tooltip) => !tooltip.disabled)
            .map((tooltip) => tooltip.message);
    }

    function accountRow(): HTMLElement {
        return element.querySelector<HTMLElement>('.user-avatar-btn')!;
    }

    function tooltipOf(label: Element): MatTooltip {
        return getDebugNode(label)!.injector.get(MatTooltip);
    }

    function logoName(): HTMLElement | null {
        return element.querySelector('.app-logo-name');
    }

    /** The logo's accessible name: null when it is hidden from assistive technology as decorative. */
    function logoAccessibleName(): string | null {
        const logo = element.querySelector('.app-logo svg')!;
        const isNamedImage = logo.getAttribute('role') === 'img' && logo.getAttribute('aria-hidden') !== 'true';
        return isNamedImage ? logo.getAttribute('aria-label') : null;
    }

    function sidebarToggle(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.logo-container app-sidebar-toggle-button button')!;
    }

    /** The labels of the top links, in order: the visible text when expanded, the aria-label when collapsed. */
    function topLinkLabels(): string[] {
        return Array.from(element.querySelectorAll<HTMLElement>('.main-nav a.sidenav-nav-link')).map(
            (link) =>
                link.querySelector('.sidenav-row-label')?.textContent?.trim() ?? link.getAttribute('aria-label') ?? ''
        );
    }

    /** What the storage does when a list lands: the list and its organization together. */
    function showPlugins(plugins: AvailablePlugin[]): void {
        availablePlugins.set(plugins);
        loadedOrgId.set(1);
        fixture.detectChanges();
    }

    /** A row that opens a list: by its aria-label (collapsed) or its visible label (expanded). */
    function listRow(label: string): HTMLButtonElement | undefined {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('.sidenav-nav-button')).find(
            (button) =>
                button.getAttribute('aria-label') === label ||
                button.querySelector('.sidenav-row-label')?.textContent?.trim() === label
        );
    }

    function popover(): HTMLElement | null {
        return TestBed.inject(OverlayContainer).getContainerElement().querySelector<HTMLElement>('.sidenav-popover');
    }

    function appLinks(container: ParentNode): HTMLAnchorElement[] {
        return Array.from(container.querySelectorAll<HTMLAnchorElement>('a.apps-list__item'));
    }

    function hrefs(links: HTMLAnchorElement[]): (string | null)[] {
        return links.map((link) => link.getAttribute('href'));
    }

    async function open(row: HTMLButtonElement): Promise<void> {
        row.click();
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    async function navigate(url: string): Promise<void> {
        await TestBed.inject(Router).navigateByUrl(url);
        fixture.detectChanges();
    }

    /** The rows between the logo and the bottom block, by their visible labels (expanded). */
    function mainLabels(): string[] {
        return Array.from(element.querySelectorAll('.main-nav > .sidenav-nav-item .sidenav-row-label')).map((label) =>
            label.textContent!.trim()
        );
    }

    function menuLinks(): HTMLAnchorElement[] {
        return Array.from(element.querySelectorAll<HTMLAnchorElement>('.main-nav a.sidenav-nav-link')).filter(
            (link) => link.querySelector('app-plugin-menu-icon') !== null
        );
    }

    function emittedToggles(): number {
        let count = 0;
        fixture.componentInstance.expandedToggle.subscribe(() => count++);
        sidebarToggle().click();
        return count;
    }

    describe('collapsed', () => {
        beforeEach(() => render(COLLAPSED_WIDTH));

        it('shows only the logo, named by itself', () => {
            expect(logoName()).toBeNull();
            expect(logoAccessibleName()).toBe('EpicStaff');
        });

        it('offers an "Open sidebar" control that asks the owner of the width to expand', () => {
            expect(sidebarToggle().getAttribute('aria-label')).toBe('Open sidebar');
            expect(emittedToggles()).toBe(1);
        });

        it('renders icons only and names each link with an aria-label', () => {
            expect(labelTexts()).toEqual([]);
            expect(navLink('Agents')!.getAttribute('aria-label')).toBe('Agents');
            expect(navLink('Settings')!.getAttribute('aria-label')).toBe('Settings');
            expect(navLink('Recycle Bin')!.getAttribute('aria-label')).toBe('Recycle Bin');
        });

        it('shows each label as a tooltip, and "Account" on the account row', () => {
            expect(tooltipTexts()).toEqual(expect.arrayContaining(['Flows', 'Recycle Bin', 'Settings', 'Account']));
        });
    });

    describe('expanded', () => {
        beforeEach(() => render(EXPANDED_WIDTH));

        it('shows the product name next to the logo, read once', () => {
            expect(logoName()!.textContent!.trim()).toBe('EpicStaff');
            expect(logoAccessibleName()).toBeNull();
        });

        it('offers an active "Close sidebar" control that asks the owner of the width to collapse', () => {
            expect(sidebarToggle().getAttribute('aria-label')).toBe('Close sidebar');
            expect(emittedToggles()).toBe(1);
        });

        it('shows the labels as text and drops the aria-label so they are not announced twice', () => {
            expect(labelTexts()).toEqual(expect.arrayContaining(['Agents', 'Flows', 'Recycle Bin', 'Settings']));
            expect(navLink('Agents')!.hasAttribute('aria-label')).toBe(false);
            expect(navLink('Settings')!.hasAttribute('aria-label')).toBe(false);
            expect(navLink('Recycle Bin')!.hasAttribute('aria-label')).toBe(false);
        });

        it('suppresses the row tooltips, which would repeat the labels', () => {
            expect(tooltipTexts()).not.toContain('Flows');
            expect(tooltipTexts()).not.toContain('Recycle Bin');
            expect(tooltipTexts()).not.toContain('Account');
        });

        it('shows the active organization and the role in it on the account row, the full name in a tooltip', () => {
            const orgLabel = accountRow().querySelector('.sidenav-row-label')!;

            expect(orgLabel.textContent!.trim()).toBe(ORG_NAME);
            expect(tooltipOf(orgLabel).message).toBe(ORG_NAME);
            expect(accountRow().querySelector('.account-role')!.textContent!.trim()).toBe('Admin');
        });

        it('shows the user on the account row when no organization is active', () => {
            activeOrgId.set(null);
            fixture.detectChanges();

            const userLabel = accountRow().querySelector('.sidenav-row-label')!;
            expect(userLabel.textContent!.trim()).toBe(DISPLAY_NAME);
            expect(tooltipOf(userLabel).message).toBe(DISPLAY_NAME);
        });

        it.each([
            ['Recycle Bin', '/recycle-bin/flows'],
            ['Settings', '/settings'],
        ])('highlights %s on its pages', async (label, url) => {
            expect(navLink(label)!.classList).not.toContain('active');

            await TestBed.inject(Router).navigateByUrl(url);
            fixture.detectChanges();

            expect(navLink(label)!.classList).toContain('active');
        });
    });

    describe('account row', () => {
        beforeEach(() => render(COLLAPSED_WIDTH));

        it.each([
            ['/workspace', true],
            ['/workspace/members', true],
            ['/profile', true],
            ['/profile/overview', true],
            ['/flows', false],
            ['/profiles', false],
        ])('on %s is highlighted: %s', async (url, highlighted) => {
            await TestBed.inject(Router).navigateByUrl(url);
            fixture.detectChanges();

            expect(accountRow().classList.contains('active')).toBe(highlighted);
        });

        it('is highlighted while its menu is open, its tooltip hidden', () => {
            expect(tooltipTexts()).toContain('Account');

            accountRow().click();
            fixture.detectChanges();

            expect(accountRow().classList).toContain('opened');
            expect(element.querySelector('app-user-menu')).not.toBeNull();
            expect(tooltipTexts()).not.toContain('Account');
        });
    });

    describe('Audit item', () => {
        function separatorBeforeAudit(): boolean {
            const auditItem = navLink('Audit')!.closest('li')!;
            return auditItem.previousElementSibling?.getAttribute('role') === 'separator';
        }

        it('is set off from the pages above it by a separator', () => {
            (TestBed.inject(ConfigService) as { isSessionAuditEnabled: boolean }).isSessionAuditEnabled = true;
            render(COLLAPSED_WIDTH);

            expect(separatorBeforeAudit()).toBe(true);
        });

        it('is shown for the user actions tab alone', () => {
            const config = TestBed.inject(ConfigService) as { isUserAuditEnabled: boolean };
            config.isUserAuditEnabled = true;
            render(COLLAPSED_WIDTH);

            expect(navLink('Audit')).toBeDefined();
        });

        it('hides the Audit nav item when no tab is allowed', () => {
            const config = TestBed.inject(ConfigService) as { isSessionAuditEnabled: boolean };
            config.isSessionAuditEnabled = true;
            vi.spyOn(TestBed.inject(PermissionsService), 'can').mockReturnValue(false);
            render(COLLAPSED_WIDTH);

            expect(navLink('Audit')).toBeUndefined();
        });

        it('leaves no separator behind when the audit trail is off', () => {
            render(COLLAPSED_WIDTH);

            expect(navLink('Audit')).toBeUndefined();
            expect(element.querySelector('.main-nav [role="separator"]')).toBeNull();
        });
    });

    describe('Recycle Bin item', () => {
        it('is labelled and active on its pages like the other items', async () => {
            render(EXPANDED_WIDTH);
            await TestBed.inject(Router).navigateByUrl('/recycle-bin/flows');
            fixture.detectChanges();

            expect(labelTexts()).toContain('Recycle Bin');
            expect(navLink('Recycle Bin')!.classList).toContain('active');
        });
    });

    describe('guided tour targets', () => {
        beforeEach(() => render(COLLAPSED_WIDTH));

        it.each([
            ['Agents', CREATE_AGENT_TOUR_ANCHORS.sidenavAgents],
            ['Flows', CREATE_FLOW_TOUR_ANCHORS.sidenavFlows],
            ['Settings', QUICK_START_TOUR_ANCHORS.sidenavSettings],
        ])('marks the %s item, and only it, for its tour', (label, anchor) => {
            const marked = element.querySelectorAll(tourAnchorSelector(anchor));

            expect(marked).toHaveLength(1);
            expect(marked[0]).toBe(navLink(label)!.closest('li'));
        });
    });

    describe('Conversations item', () => {
        beforeEach(() => render(COLLAPSED_WIDTH));

        it('opens the bindings list and stays active on every binding page', async () => {
            const router = TestBed.inject(Router);

            navLink('Conversations')!.click();
            await fixture.whenStable();
            expect(router.url).toBe('/chat-bindings');

            await router.navigateByUrl('/chat-bindings/b-1');
            fixture.detectChanges();
            expect(navLink('Conversations')!.classList).toContain('active');
        });

        it('links its waiting count to the all-bindings inbox', () => {
            const badgeLink = element.querySelector<HTMLAnchorElement>('.sidenav-badge-link')!;

            expect(badgeLink.textContent!.trim()).toBe(String(WAITING_COUNT));
            expect(badgeLink.getAttribute('href')).toBe('/chat-bindings/all');
            expect(badgeLink.getAttribute('aria-label')).toBe('Conversations inbox: 4 waiting for a person');
        });
    });

    describe('Apps row', () => {
        it('replaces the per-plugin rows: one row below a divider, after the fixed items', () => {
            render(EXPANDED_WIDTH);
            showPlugins([ATLAS, WEATHER]);

            expect(topLinkLabels()).toEqual(STATIC_TOP_LABELS);
            expect(element.querySelector('.main-nav a[href^="/plugins/"]')).toBeNull();
            const appsItem = listRow('Apps')!.closest('li')!;
            expect(appsItem.previousElementSibling?.getAttribute('role')).toBe('separator');
            expect(appsItem.nextElementSibling).toBeNull();
        });

        it('is absent, divider and all, when no app is available (platform off, no organization, none granted)', () => {
            render(EXPANDED_WIDTH);

            expect(listRow('Apps')).toBeUndefined();
            expect(element.querySelector('.main-nav [role="separator"]')).toBeNull();
        });

        it('follows the list: gone on an org switch, back when the new list arrives', () => {
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);
            expect(listRow('Apps')).toBeDefined();

            showPlugins([]);
            expect(listRow('Apps')).toBeUndefined();

            showPlugins([ATLAS]);
            expect(listRow('Apps')).toBeDefined();
        });

        it('opens a popover of the apps, headed with the organization, focused on the first app', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([ATLAS, WEATHER]);
            const row = listRow('Apps')!;
            expect(row.getAttribute('aria-expanded')).toBe('false');
            expect(row.getAttribute('aria-haspopup')).toBe('dialog');

            await open(row);

            expect(row.getAttribute('aria-expanded')).toBe('true');
            expect(popover()!.getAttribute('role')).toBe('dialog');
            expect(popover()!.getAttribute('aria-label')).toBe('Apps');
            expect(popover()!.querySelector('.apps-list__organization')!.textContent!.trim()).toBe(ORG_NAME);
            expect(hrefs(appLinks(popover()!))).toEqual(['/plugins/atlas', '/plugins/weather']);
            expect(document.activeElement).toBe(appLinks(popover()!)[0]);
        });

        it('focuses the search field when the popover has one', async () => {
            render(EXPANDED_WIDTH);
            showPlugins(
                Array.from({ length: 7 }, (_, index) =>
                    buildAvailablePlugin({ identifier: `app-${index}`, name: `App ${index}` })
                )
            );

            await open(listRow('Apps')!);

            expect(document.activeElement).toBe(popover()!.querySelector('app-search input'));
        });

        it('closes on Escape and gives the focus back to its row', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([ATLAS, WEATHER]);
            const row = listRow('Apps')!;
            await open(row);

            popover()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
            fixture.detectChanges();

            expect(popover()).toBeNull();
            expect(row.getAttribute('aria-expanded')).toBe('false');
            expect(document.activeElement).toBe(row);
        });

        it('closes when the row is pressed again, and when an app is followed', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([ATLAS, WEATHER]);
            await open(listRow('Apps')!);

            await open(listRow('Apps')!);
            expect(popover()).toBeNull();

            await open(listRow('Apps')!);
            appLinks(popover()!)[1].click();
            await fixture.whenStable();
            fixture.detectChanges();

            expect(TestBed.inject(Router).url).toBe('/plugins/weather');
            expect(popover()).toBeNull();
        });

        it.each([
            { superadmin: true, shown: true },
            { superadmin: false, shown: false },
        ])('offers "Manage apps" to a SuperAdmin only ($superadmin)', async ({ superadmin, shown }) => {
            isSuperadmin = superadmin;
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);

            await open(listRow('Apps')!);

            const manage = popover()!.querySelector<HTMLAnchorElement>('.apps-list-footer-link');
            expect(manage !== null).toBe(shown);
            if (manage) {
                expect(manage.textContent!.trim()).toBe('Manage apps');
                expect(manage.getAttribute('href')).toBe('/workspace/plugins');
            }
        });

        it('marks a newly granted app: a dot on the row until the list opens, a tag while it is open', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);
            TestBed.tick();
            showPlugins([ATLAS, WEATHER]);
            const row = listRow('Apps')!;
            expect(row.querySelector('.sidenav-new-dot')).not.toBeNull();
            expect(row.querySelector('.visually-hidden')!.textContent!.trim()).toBe(', new apps available');

            await open(row);

            expect(row.querySelector('.sidenav-new-dot')).toBeNull();
            const tagged = appLinks(popover()!).filter((link) => link.querySelector('.apps-list__new'));
            expect(hrefs(tagged)).toEqual(['/plugins/atlas']);

            await open(row);
            await open(row);
            expect(popover()!.querySelector('.apps-list__new')).toBeNull();
        });

        it('lists the apps inline under the row in the drawer, not in a popover', async () => {
            fixture.componentRef.setInput('inDrawer', true);
            isSuperadmin = true;
            render(EXPANDED_WIDTH);
            showPlugins([ATLAS, WEATHER]);
            const row = listRow('Apps')!;
            expect(row.hasAttribute('aria-haspopup')).toBe(false);

            await open(row);

            expect(popover()).toBeNull();
            const inline = element.querySelector<HTMLElement>('#sidenav-apps-list')!;
            expect(row.getAttribute('aria-controls')).toBe('sidenav-apps-list');
            expect(inline.previousElementSibling).toBe(row.closest('li'));
            expect(hrefs(appLinks(inline))).toEqual(['/plugins/atlas', '/plugins/weather']);
            expect(inline.querySelector('app-search')).toBeNull();
            expect(inline.querySelector('.apps-list-footer-link')!.textContent!.trim()).toBe('Manage apps');
        });

        it('opens a popover from a collapsed drawer, where names do not fit under the row', async () => {
            fixture.componentRef.setInput('inDrawer', true);
            render(COLLAPSED_WIDTH);
            showPlugins([WEATHER]);

            await open(listRow('Apps')!);

            expect(popover()).not.toBeNull();
        });

        it('is an icon named by its aria-label when collapsed, its tooltip hidden while its popover is open', async () => {
            render(COLLAPSED_WIDTH);
            showPlugins([WEATHER]);
            const row = listRow('Apps')!;
            expect(row.getAttribute('aria-label')).toBe('Apps');
            expect(tooltipTexts()).toContain('Apps');

            await open(row);
            expect(tooltipTexts()).not.toContain('Apps');
        });
    });

    describe('Exports and imports row', () => {
        function answerJobs(statuses: TransferJobStatus[]): void {
            TestBed.tick();
            const results = statuses.map((status, index) => ({
                id: `job-${index}`,
                kind: 'export',
                main_entity: 'Flow',
                status,
                display_name: `Flow ${index}`,
                file_name: null,
                result: null,
                error: null,
                created_at: '2026-11-06T10:00:00Z',
                finished_at: null,
                expires_at: null,
            }));
            TestBed.inject(HttpTestingController)
                .match((request) => request.url === '/api/transfer-jobs/')
                .filter((request) => !request.cancelled)
                .forEach((request) => {
                    const statuses = request.request.params.getAll('status');
                    const listed = statuses ? results.filter((job) => statuses.includes(job.status)) : results;
                    request.flush({ count: listed.length, results: listed });
                });
            fixture.detectChanges();
        }

        function dot(): HTMLElement | null {
            return element.querySelector<HTMLElement>('[data-test="sidenav-jobs-dot"]');
        }

        function jobsRow(): HTMLButtonElement {
            return element.querySelector<HTMLButtonElement>('[data-test="sidenav-jobs-row"]')!;
        }

        it('sits after Settings', () => {
            render(EXPANDED_WIDTH);

            expect(listRow('Exports and imports')!.closest('li')!.previousElementSibling).toBe(
                navLink('Settings')!.closest('li')
            );
        });

        it('marks the row with a dot, not a count, while exports or imports are queued or running', () => {
            render(COLLAPSED_WIDTH);
            answerJobs(['running', 'queued', 'completed', 'failed']);

            expect(dot()).not.toBeNull();
            expect(jobsRow().textContent?.trim()).toBe('');
            expect(jobsRow().getAttribute('aria-label')).toBe('Exports and imports, 2 in progress');
            expect(tooltipOf(jobsRow()).message).toBe('Exports and imports, 2 in progress');
        });

        it('says how many are in progress in the expanded row, without showing a count', () => {
            render(EXPANDED_WIDTH);
            answerJobs(['running', 'completed']);

            expect(dot()).not.toBeNull();
            expect(jobsRow().querySelector('.sidenav-row-label')?.textContent?.trim()).toBe('Exports and imports');
            expect(jobsRow().querySelector('.sidenav-link-icon')?.textContent?.trim()).toBe('');
            expect(jobsRow().querySelector('.visually-hidden')?.textContent?.trim()).toBe(', 1 in progress');
        });

        it('shows no dot when nothing is in progress', () => {
            render(COLLAPSED_WIDTH);
            answerJobs(['completed', 'failed']);

            expect(dot()).toBeNull();
            expect(jobsRow().getAttribute('aria-label')).toBe('Exports and imports');
            expect(tooltipOf(jobsRow()).message).toBe('Exports and imports');
        });

        it('opens the list of jobs in a popover', async () => {
            render(COLLAPSED_WIDTH);
            answerJobs(['running']);

            await open(listRow('Exports and imports, 1 in progress')!);
            answerJobs(['running']);

            expect(popover()?.getAttribute('aria-label')).toBe('Exports and imports');
            expect(popover()?.querySelector('[data-test="transfer-job"]')?.textContent).toContain('Flow 0');
            // The dot stays while the list is open.
            expect(dot()).not.toBeNull();
        });

        it('is absent in an app', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);

            await navigate('/plugins/weather');

            expect(listRow('Exports and imports')).toBeUndefined();
        });

        describe('with the Clear all confirmation open over its popover', () => {
            function confirmationDialog(): HTMLElement | null {
                return TestBed.inject(OverlayContainer)
                    .getContainerElement()
                    .querySelector<HTMLElement>('app-confirmation-dialog');
            }

            /** A press as the browser sends it: the pointer goes down, then the click. */
            async function press(target: Element): Promise<void> {
                target.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
                target.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                fixture.detectChanges();
                await fixture.whenStable();
                fixture.detectChanges();
            }

            async function openClearAllConfirmation(): Promise<void> {
                render(EXPANDED_WIDTH);
                answerJobs(['completed']);
                await open(listRow('Exports and imports')!);
                answerJobs(['completed']);
                await press(popover()!.querySelector('[data-test="transfer-jobs-clear-all"] button')!);
                expect(confirmationDialog()).not.toBeNull();
            }

            it('stays open while the user clicks in the dialog and answers it', async () => {
                await openClearAllConfirmation();

                await press(confirmationDialog()!.querySelector('.dialog-message')!);
                expect(popover()).not.toBeNull();

                await press(confirmationDialog()!.querySelector('.cancel-button')!);
                expect(confirmationDialog()).toBeNull();
                expect(popover()).not.toBeNull();
                expect(listRow('Exports and imports')!.getAttribute('aria-expanded')).toBe('true');
            });

            it('stays open when the dialog is dismissed from its backdrop', async () => {
                await openClearAllConfirmation();

                await press(
                    TestBed.inject(OverlayContainer).getContainerElement().querySelector('.cdk-overlay-backdrop')!
                );

                expect(confirmationDialog()).toBeNull();
                expect(popover()).not.toBeNull();
            });

            it('closes on a click on the page once the dialog is answered', async () => {
                await openClearAllConfirmation();
                await press(confirmationDialog()!.querySelector('.cancel-button')!);

                await press(document.body);

                expect(popover()).toBeNull();
                expect(listRow('Exports and imports')!.getAttribute('aria-expanded')).toBe('false');
            });

            it('leaves Escape to the dialog: it closes the dialog only', async () => {
                await openClearAllConfirmation();

                // The CDK overlays read the deprecated `keyCode`, so the press carries it as a browser's would.
                confirmationDialog()!.dispatchEvent(
                    new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true })
                );
                fixture.detectChanges();
                await fixture.whenStable();
                fixture.detectChanges();

                expect(confirmationDialog()).toBeNull();
                expect(popover()).not.toBeNull();
            });
        });
    });

    describe('Help row', () => {
        beforeEach(() => tours.set([QUICK_START_TOUR, CREATE_AGENT_TOUR]));

        function guides(container: ParentNode): HTMLButtonElement[] {
            return Array.from(container.querySelectorAll<HTMLButtonElement>('button.help-menu__item'));
        }

        function guideLabels(container: ParentNode): string[] {
            return guides(container).map((guide) => guide.textContent!.trim());
        }

        /** Renders, and lets what the render schedules (the tour's start) run. */
        async function settle(): Promise<void> {
            fixture.detectChanges();
            await fixture.whenStable();
            fixture.detectChanges();
        }

        async function pick(guide: HTMLButtonElement): Promise<void> {
            guide.click();
            await settle();
        }

        it('is absent when the user has no tour to take', () => {
            tours.set([]);
            render(EXPANDED_WIDTH);

            expect(listRow('Help')).toBeUndefined();
        });

        it('sits after Exports and imports, above the account', () => {
            render(EXPANDED_WIDTH);

            const helpItem = listRow('Help')!.closest('li')!;
            expect(helpItem.previousElementSibling).toBe(listRow('Exports and imports')!.closest('li'));
            expect(helpItem.nextElementSibling!.getAttribute('role')).toBe('separator');
            expect(helpItem.nextElementSibling!.nextElementSibling).toBe(accountRow().closest('li'));
        });

        it('is absent in an app, like Settings', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);

            await navigate('/plugins/weather');

            expect(listRow('Help')).toBeUndefined();
        });

        it('is an icon named "Help" with a tooltip when collapsed, and shows the label when expanded', () => {
            render(COLLAPSED_WIDTH);
            expect(listRow('Help')!.getAttribute('aria-label')).toBe('Help');
            expect(tooltipTexts()).toContain('Help');

            render(EXPANDED_WIDTH);
            const row = listRow('Help')!;
            expect(row.hasAttribute('aria-label')).toBe(false);
            expect(row.querySelector('.sidenav-row-label')!.textContent!.trim()).toBe('Help');
            expect(tooltipTexts()).not.toContain('Help');
        });

        it('opens the Help popover, headed "Guides", that lists the tours, focused on the first one', async () => {
            render(EXPANDED_WIDTH);
            const row = listRow('Help')!;
            expect(row.getAttribute('aria-expanded')).toBe('false');
            expect(row.getAttribute('aria-haspopup')).toBe('dialog');

            await open(row);

            expect(row.getAttribute('aria-expanded')).toBe('true');
            expect(popover()!.getAttribute('role')).toBe('dialog');
            expect(popover()!.getAttribute('aria-label')).toBe('Help');
            expect(popover()!.querySelector('.help-menu__heading')!.textContent!.trim()).toBe('Guides');
            expect(guideLabels(popover()!)).toEqual(['Quick Start Tour', 'Create Your First Agent']);
            expect(document.activeElement).toBe(guides(popover()!)[0]);
        });

        it('closes on Escape, giving the focus back to its row, and when the row is pressed again', async () => {
            render(EXPANDED_WIDTH);
            const row = listRow('Help')!;
            await open(row);

            popover()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
            fixture.detectChanges();

            expect(popover()).toBeNull();
            expect(row.getAttribute('aria-expanded')).toBe('false');
            expect(document.activeElement).toBe(row);

            await open(row);
            await open(row);
            expect(popover()).toBeNull();
        });

        it('starts the tour picked once its popover has closed, with the focus on Help for the tour to give back', async () => {
            render(EXPANDED_WIDTH);
            const row = listRow('Help')!;
            await open(row);
            const atStart: { isPopoverShown: boolean; isFocusOnHelp: boolean }[] = [];
            startTour.mockImplementation(() => {
                atStart.push({ isPopoverShown: popover() !== null, isFocusOnHelp: document.activeElement === row });
                return Promise.resolve();
            });

            await pick(guides(popover()!)[1]);

            expect(startTour.mock.calls).toEqual([['create-agent']]);
            expect(atStart).toEqual([{ isPopoverShown: false, isFocusOnHelp: true }]);
        });

        describe('in the drawer', () => {
            let drawer: AppNavigationDrawerService;
            /** The page's control that opened the drawer: the drawer gives the focus back to it when it closes. */
            let drawerOpener: HTMLButtonElement;
            /** For each tour started: whether the drawer was still open, and whether the focus was back on its opener. */
            let atStart: { isDrawerOpen: boolean; isFocusOnDrawerOpener: boolean }[];

            beforeEach(() => {
                fixture.componentRef.setInput('inDrawer', true);
                drawer = TestBed.inject(AppNavigationDrawerService);
                drawerOpener = document.body.appendChild(document.createElement('button'));
                drawer.open(drawerOpener);
                atStart = [];
                startTour.mockImplementation(() => {
                    atStart.push({
                        isDrawerOpen: drawer.isOpen(),
                        isFocusOnDrawerOpener: document.activeElement === drawerOpener,
                    });
                    return Promise.resolve();
                });
            });

            afterEach(() => drawerOpener.remove());

            it('lists the tours inline under the row, and starts the one picked once the drawer has closed and given the focus back', async () => {
                render(EXPANDED_WIDTH);
                const row = listRow('Help')!;
                expect(row.hasAttribute('aria-haspopup')).toBe(false);

                await open(row);

                expect(popover()).toBeNull();
                const inline = element.querySelector<HTMLElement>('#sidenav-help-list')!;
                expect(row.getAttribute('aria-controls')).toBe('sidenav-help-list');
                expect(inline.previousElementSibling).toBe(row.closest('li'));
                expect(inline.querySelector('.help-menu__heading')).toBeNull();
                expect(guideLabels(inline)).toEqual(['Quick Start Tour', 'Create Your First Agent']);

                await pick(guides(inline)[0]);

                expect(startTour.mock.calls).toEqual([['quick-start']]);
                expect(atStart).toEqual([{ isDrawerOpen: false, isFocusOnDrawerOpener: true }]);
                expect(element.querySelector('#sidenav-help-list')).toBeNull();
            });

            it('waits, like the drawer, for a navigation in progress before starting the tour', async () => {
                const router = TestBed.inject(Router);
                /** The guard of the navigation in progress, waiting for its answer. */
                const waitingGuards: ((allowed: boolean) => void)[] = [];
                router.resetConfig([
                    {
                        path: 'slow',
                        canActivate: [() => new Promise<boolean>((resolve) => waitingGuards.push(resolve))],
                        children: [],
                    },
                    { path: '**', children: [] },
                ]);
                render(EXPANDED_WIDTH);
                await open(listRow('Help')!);
                const navigation = router.navigateByUrl('/slow');
                await vi.waitFor(() => expect(waitingGuards).toHaveLength(1));

                // Rendered, but not settled: settling would wait for the navigation.
                guides(element.querySelector('#sidenav-help-list')!)[1].click();
                fixture.detectChanges();
                expect(startTour).not.toHaveBeenCalled();

                waitingGuards[0](true);
                await navigation;
                await settle();

                expect(startTour.mock.calls).toEqual([['create-agent']]);
                expect(atStart).toEqual([{ isDrawerOpen: false, isFocusOnDrawerOpener: true }]);
            });
        });

        it('leaves the "new" mark of the Apps row alone', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);
            TestBed.tick();
            showPlugins([ATLAS, WEATHER]);

            await open(listRow('Help')!);

            expect(listRow('Apps')!.querySelector('.sidenav-new-dot')).not.toBeNull();
        });

        it.each([
            { from: 'Apps', to: 'Help', popoverLabel: 'Help' },
            { from: 'Help', to: 'Apps', popoverLabel: 'Apps' },
        ])('opens $to straight from the open $from popover, closing that one', async ({ from, to, popoverLabel }) => {
            render(EXPANDED_WIDTH);
            showPlugins([WEATHER]);
            await open(listRow(from)!);

            await open(listRow(to)!);

            const popovers = TestBed.inject(OverlayContainer)
                .getContainerElement()
                .querySelectorAll('.sidenav-popover');
            expect(Array.from(popovers).map((shown) => shown.getAttribute('aria-label'))).toEqual([popoverLabel]);
            expect(listRow(from)!.getAttribute('aria-expanded')).toBe('false');
            expect(listRow(to)!.getAttribute('aria-expanded')).toBe('true');
        });

        it('goes away with its popover when the user has no tour left (an org switch), and comes back closed', async () => {
            render(EXPANDED_WIDTH);
            await open(listRow('Help')!);

            tours.set([]);
            fixture.detectChanges();
            expect(listRow('Help')).toBeUndefined();
            expect(popover()).toBeNull();

            tours.set([CREATE_AGENT_TOUR]);
            fixture.detectChanges();
            expect(listRow('Help')!.getAttribute('aria-expanded')).toBe('false');
            expect(popover()).toBeNull();
        });
    });

    describe('Version label', () => {
        const SYSTEM_INFO: SystemInfo = {
            version: 'v1.6.0',
            git_ref: 'main',
            git_sha: '3f9c2a1e8b7d4c5a6e9f0123456789abcdef0123',
            commit_date: '2026-11-24T08:00:00Z',
            import_version: 6,
            features: { chats: true, plugins: false, session_audit: true, user_audit: false },
        };

        function versionButton(): HTMLButtonElement | null {
            return element.querySelector<HTMLButtonElement>('.sidenav-version button');
        }

        /** The backend answers the build request the sidebar made when it was created. */
        function answerSystemInfo(body: SystemInfo | null): void {
            const request = TestBed.inject(HttpTestingController).expectOne('/api/system-info/');
            if (body) {
                request.flush(body);
            } else {
                request.flush('boom', { status: 500, statusText: 'Server Error' });
            }
            fixture.detectChanges();
        }

        it('shows the product and the version under the account row when expanded', () => {
            render(EXPANDED_WIDTH);
            answerSystemInfo(SYSTEM_INFO);

            const parts = Array.from(versionButton()!.querySelectorAll('span')).map((part) => part.textContent!.trim());
            expect(parts).toEqual(['EpicStaff', 'v1.6.0']);
            expect(versionButton()!.closest('li')!.previousElementSibling).toBe(accountRow().closest('li'));
        });

        it.each<[string, Partial<SystemInfo>, string]>([
            ['the version of a release', {}, 'v1.6.0'],
            ['the short commit of a branch build', { version: null, git_ref: 'feat/a-long-branch-name' }, '3f9c2a1'],
            ['local for a build with no commit', { version: null, git_ref: null, git_sha: null }, 'local'],
        ])('shows %s when collapsed', (_name, overrides, expected) => {
            render(COLLAPSED_WIDTH);
            answerSystemInfo({ ...SYSTEM_INFO, ...overrides });

            expect(versionButton()!.textContent!.trim()).toBe(expected);
        });

        it('leaves no version row while the build is loading or when it cannot be loaded', () => {
            render(EXPANDED_WIDTH);
            expect(element.querySelector('li.sidenav-version')).toBeNull();

            answerSystemInfo(null);

            expect(element.querySelector('li.sidenav-version')).toBeNull();
            expect(accountRow().closest('li')!.nextElementSibling).toBeNull();
        });

        it('closes the Help popover when the About dialog opens from its About row', async () => {
            tours.set([QUICK_START_TOUR]);
            const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue(undefined as never);
            render(COLLAPSED_WIDTH);
            answerSystemInfo(SYSTEM_INFO);
            await open(listRow('Help')!);
            expect(popover()).not.toBeNull();

            popover()!.querySelector<HTMLButtonElement>('button.help-menu__about')!.click();
            fixture.detectChanges();
            await fixture.whenStable();

            expect(openDialog).toHaveBeenCalledWith(AboutDialogComponent, expect.anything());
            expect(popover()).toBeNull();
        });
    });

    describe('in an app', () => {
        async function openApp(url: string, width = EXPANDED_WIDTH): Promise<void> {
            render(width);
            showPlugins([ATLAS, WEATHER]);
            await navigate(url);
        }

        it("swaps EpicStaff's rows for the way back, the app switcher and the app's menu", async () => {
            await openApp('/plugins/atlas/projects/2');

            expect(mainLabels()).toEqual(['Back to EpicStaff', 'Atlas', 'Overview', 'Projects', 'Reports']);
            const separators = element.querySelectorAll('.main-nav > [role="separator"]');
            expect(separators.length).toBe(1);
            expect(separators[0].nextElementSibling!.textContent).toContain('Overview');
        });

        it('leads back to the last EpicStaff page shown in this tab', async () => {
            render(EXPANDED_WIDTH);
            showPlugins([ATLAS]);
            TestBed.inject(AppReturnUrlService).record('/storage/files?folder=7');

            await navigate('/plugins/atlas');

            expect(navLink('Back to EpicStaff')!.getAttribute('href')).toBe('/storage/files?folder=7');
        });

        it("links each menu item to its page in the app, drawn with the item's own icon", async () => {
            await openApp('/plugins/atlas');

            expect(hrefs(menuLinks())).toEqual(['/plugins/atlas', '/plugins/atlas/projects', '/plugins/atlas/reports']);
            expect(
                menuLinks()[1].querySelector<HTMLElement>('app-plugin-menu-icon')!.style.getPropertyValue('mask-image')
            ).toBe('url("/api/plugin-public/atlas/icons/projects.svg/?v=2.0.0")');
        });

        it('marks the item the page belongs to, following every navigation, as one a plugin page makes', async () => {
            await openApp('/plugins/atlas');
            const current = (): [string | null, string | null][] =>
                menuLinks()
                    .filter((link) => link.hasAttribute('aria-current'))
                    .map((link) => [link.getAttribute('href'), link.getAttribute('aria-current')]);
            expect(current()).toEqual([['/plugins/atlas', 'page']]);

            // What the host page does when the page reports `nav.changed`. A page below the item's: not its page.
            await TestBed.inject(Router).navigate(['/plugins', 'atlas', 'projects', '2'], { replaceUrl: true });
            fixture.detectChanges();
            expect(current()).toEqual([['/plugins/atlas/projects', 'true']]);
            expect(menuLinks()[1].classList).toContain('active');

            await navigate('/plugins/atlas/projects?tab=1');
            expect(current()).toEqual([['/plugins/atlas/projects', 'page']]);

            await navigate('/plugins/atlas/settings');
            expect(current()).toEqual([]);
        });

        it('shows no divider and no menu for an app without one', async () => {
            await openApp('/plugins/weather');

            expect(mainLabels()).toEqual(['Back to EpicStaff', 'Weather']);
            expect(element.querySelector('.main-nav [role="separator"]')).toBeNull();
        });

        it('names an app missing from the list by its identifier, with a placeholder icon and no menu', async () => {
            await openApp('/plugins/gone/projects');

            expect(mainLabels()).toEqual(['Back to EpicStaff', 'gone']);
            expect(listRow('gone')!.querySelector('app-plugin-icon .plugin-icon--placeholder')).not.toBeNull();
        });

        it('keeps only the account row at the bottom: no Recycle Bin, no Settings', async () => {
            await openApp('/plugins/atlas');

            expect(navLink('Recycle Bin')).toBeUndefined();
            expect(navLink('Settings')).toBeUndefined();
            expect(accountRow()).not.toBeNull();
        });

        it('switches apps from a popover that checks the current one and opens the page in a new tab', async () => {
            await openApp('/plugins/atlas/projects?tab=1');
            const switcher = listRow('Atlas')!;
            expect(switcher.querySelector('.visually-hidden')!.textContent!.trim()).toBe(', switch app');

            await open(switcher);

            expect(popover()!.getAttribute('aria-label')).toBe('Switch app');
            const links = appLinks(popover()!);
            expect(hrefs(links)).toEqual(['/plugins/atlas', '/plugins/weather']);
            expect(links[0].getAttribute('aria-current')).toBe('true');
            expect(links[1].hasAttribute('aria-current')).toBe(false);
            const newTab = popover()!.querySelector<HTMLAnchorElement>('.apps-list-footer-link')!;
            expect(newTab.textContent!.trim()).toBe('Open in a new tab');
            expect(newTab.getAttribute('href')).toBe('/plugins/atlas/projects?tab=1');
            expect(newTab.getAttribute('target')).toBe('_blank');
            expect(newTab.getAttribute('rel')).toBe('noopener');
        });

        it("goes back to EpicStaff's rows when the address leaves the app", async () => {
            await openApp('/plugins/atlas');

            await navigate('/flows');

            expect(topLinkLabels()).toEqual(STATIC_TOP_LABELS);
            expect(listRow('Apps')).toBeDefined();
            expect(navLink('Back to EpicStaff')).toBeUndefined();
        });

        it('names every row by its aria-label and shows it as a tooltip when collapsed', async () => {
            await openApp('/plugins/atlas', COLLAPSED_WIDTH);

            expect(labelTexts()).toEqual([]);
            expect(navLink('Back to EpicStaff')).toBeDefined();
            expect(listRow('Atlas, switch app')).toBeDefined();
            expect(menuLinks().map((link) => link.getAttribute('aria-label'))).toEqual([
                'Overview',
                'Projects',
                'Reports',
            ]);

            expect(tooltipTexts()).toEqual(
                expect.arrayContaining(['Back to EpicStaff', 'Atlas, switch app', 'Overview', 'Projects', 'Reports'])
            );

            await open(listRow('Atlas, switch app')!);
            expect(tooltipTexts()).not.toContain('Atlas, switch app');
        });
    });
});

@Component({ template: '' })
class StubDialogComponent {}

describe('LeftSidebarComponent page shortcuts', () => {
    let fixture: ComponentFixture<LeftSidebarComponent>;
    let router: Router;
    let hiddenResources: Set<ResourceCode>;
    let leaveFlowAllowed: boolean;
    let workspaceAllowed: boolean;
    let settingsAllowed: boolean;
    let config: { isSessionAuditEnabled: boolean; isUserAuditEnabled: boolean };
    let availablePlugins: WritableSignal<AvailablePlugin[]>;
    let tours: WritableSignal<readonly TourDefinition[]>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        hiddenResources = new Set();
        leaveFlowAllowed = true;
        workspaceAllowed = true;
        settingsAllowed = true;
        config = { isSessionAuditEnabled: false, isUserAuditEnabled: false };
        availablePlugins = signal<AvailablePlugin[]>([]);
        tours = signal<readonly TourDefinition[]>([]);
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: AvailablePluginsStorageService,
                    useValue: { plugins: availablePlugins, loadedOrgId: signal(1) },
                },
                provideRouter([
                    { path: 'workspace', children: [{ path: 'users', children: [] }] },
                    { path: 'agents', children: [] },
                    { path: 'tools', children: [] },
                    { path: 'venvs', children: [] },
                    { path: 'storage', children: [] },
                    { path: 'flows', children: [] },
                    { path: 'flows/:id', children: [], canDeactivate: [() => leaveFlowAllowed] },
                    { path: 'chats', children: [] },
                    { path: 'audit', children: [] },
                    { path: 'recycle-bin', children: [{ path: 'flows', children: [] }] },
                    { path: 'settings', children: [] },
                    { path: 'profile', children: [{ path: 'overview', children: [] }] },
                    { path: 'plugins', children: [{ path: '**', children: [] }] },
                    { path: 'unlisted', children: [] },
                ]),
                { provide: ProfileService, useValue: { currentUserSignal: signal(USER) } },
                { provide: ActiveOrgService, useValue: { activeOrgId: signal(1) } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode) => !hiddenResources.has(resource),
                        resolveStorageTab: () => 'files',
                        canOpenConfigureModelsDialog: () => settingsAllowed,
                        canAccessWorkspace: () => workspaceAllowed,
                        resolveDefaultRoute: () => '/agents',
                        isSuperadmin: false,
                    },
                },
                // The Help row lists the tours: none unless a test gives some.
                { provide: GuidedTourService, useValue: { replayableTours: tours, start: vi.fn() } },
                { provide: ConfigService, useValue: config },
            ],
        });

        router = TestBed.inject(Router);
        fixture = TestBed.createComponent(LeftSidebarComponent);
        fixture.componentRef.setInput('width', COLLAPSED_WIDTH);
        fixture.detectChanges();
    });

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        document.body.querySelectorAll('[data-test-editable]').forEach((element) => element.remove());
        // The real sidebar records the apps it has seen in localStorage; left behind, that entry leaks into
        // later spec files sharing the worker.
        localStorage.clear();
        sessionStorage.clear();
    });

    async function startAt(url: string): Promise<void> {
        await router.navigateByUrl(url);
        fixture.detectChanges();
    }

    async function press(
        code: 'ArrowUp' | 'ArrowDown',
        options: KeyboardEventInit = {},
        target: EventTarget = document.body
    ): Promise<KeyboardEvent> {
        const event = new KeyboardEvent('keydown', {
            code,
            key: code,
            altKey: true,
            bubbles: true,
            cancelable: true,
            ...options,
        });
        target.dispatchEvent(event);
        await fixture.whenStable();
        return event;
    }

    function editable(html: string): HTMLElement {
        const container = document.createElement('div');
        container.setAttribute('data-test-editable', '');
        container.innerHTML = html;
        document.body.appendChild(container);
        return container.querySelector<HTMLElement>('[data-target]')!;
    }

    it.each([
        { start: '/agents', code: 'ArrowDown', expected: '/tools' },
        { start: '/tools', code: 'ArrowUp', expected: '/agents' },
        { start: '/agents', code: 'ArrowUp', expected: '/workspace' },
        { start: '/workspace/users', code: 'ArrowDown', expected: '/agents' },
        { start: '/flows/3', code: 'ArrowDown', expected: '/chats' },
        { start: '/flows/3', code: 'ArrowUp', expected: '/storage' },
        { start: '/chats', code: 'ArrowDown', expected: '/recycle-bin' },
        { start: '/recycle-bin', code: 'ArrowDown', expected: '/settings' },
        { start: '/recycle-bin/flows', code: 'ArrowUp', expected: '/chats' },
        { start: '/settings', code: 'ArrowUp', expected: '/recycle-bin' },
        { start: '/unlisted', code: 'ArrowDown', expected: '/workspace' },
        { start: '/settings', code: 'ArrowDown', expected: '/profile' },
        { start: '/profile/overview', code: 'ArrowUp', expected: '/settings' },
        { start: '/unlisted', code: 'ArrowUp', expected: '/profile' },
        { start: '/workspace', code: 'ArrowUp', expected: '/workspace' },
        { start: '/profile', code: 'ArrowDown', expected: '/profile' },
    ] as const)('Alt+$code from $start goes to $expected', async ({ start, code, expected }) => {
        await startAt(start);

        await press(code);

        expect(router.url).toBe(expected);
    });

    it('prevents the browser default only when it navigates', async () => {
        await startAt('/workspace');

        expect((await press('ArrowUp')).defaultPrevented).toBe(false);
        expect((await press('ArrowDown')).defaultPrevented).toBe(true);
    });

    it('steps from Agent Chats to Audit when the audit trail is shown', async () => {
        config.isSessionAuditEnabled = true;
        await startAt('/chats');

        await press('ArrowDown');

        expect(router.url).toBe('/audit');
    });

    it('steps from Agent Chats to Recycle Bin past the Apps row, which leads to no page', async () => {
        availablePlugins.set([ATLAS, WEATHER]);
        await startAt('/chats');

        await press('ArrowDown');

        expect(router.url).toBe('/recycle-bin');
    });

    it('steps from Settings to Profile past the Help row, which leads to no page', async () => {
        tours.set([QUICK_START_TOUR]);
        await startAt('/settings');

        await press('ArrowDown');

        expect(router.url).toBe('/profile');
    });

    it.each(['ArrowDown', 'ArrowUp'] as const)('leaves Alt+%s to the page in an app', async (code) => {
        availablePlugins.set([ATLAS, WEATHER]);
        await startAt('/plugins/atlas/projects');

        const event = await press(code);

        expect(router.url).toBe('/plugins/atlas/projects');
        expect(event.defaultPrevented).toBe(false);
    });

    it.each([
        {
            name: 'Tools',
            hide: () => hiddenResources.add(ResourceCode.Tools),
            start: '/agents',
            code: 'ArrowDown',
            expected: '/venvs',
        },
        {
            name: 'Administration',
            hide: () => (workspaceAllowed = false),
            start: '/agents',
            code: 'ArrowUp',
            expected: '/agents',
        },
        {
            name: 'Settings',
            hide: () => (settingsAllowed = false),
            start: '/recycle-bin',
            code: 'ArrowDown',
            expected: '/profile',
        },
    ] as const)('skips $name when the user may not see it', async ({ hide, start, code, expected }) => {
        hide();
        await startAt(start);

        await press(code);

        expect(router.url).toBe(expected);
    });

    it('goes through the router guards, so a flow with unsaved changes is not left', async () => {
        leaveFlowAllowed = false;
        await startAt('/flows/3');

        await press('ArrowDown');

        expect(router.url).toBe('/flows/3');
    });

    it.each([
        { name: 'Ctrl', options: { ctrlKey: true } },
        { name: 'Shift', options: { shiftKey: true } },
        { name: 'Meta', options: { metaKey: true } },
        { name: 'no Alt', options: { altKey: false } },
        { name: 'a held-down key', options: { repeat: true } },
    ])('ignores the key with $name', async ({ options }) => {
        await startAt('/agents');

        const event = await press('ArrowDown', options);

        expect(router.url).toBe('/agents');
        expect(event.defaultPrevented).toBe(false);
    });

    it.each([
        { name: 'an input', html: '<input data-target />' },
        { name: 'a textarea', html: '<textarea data-target></textarea>' },
        { name: 'a select', html: '<select data-target></select>' },
        { name: 'a contenteditable element', html: '<div contenteditable="true"><span data-target></span></div>' },
        { name: 'the code editor', html: '<div class="monaco-editor"><div data-target></div></div>' },
    ])('ignores the key while typing in $name', async ({ html }) => {
        await startAt('/agents');

        await press('ArrowDown', {}, editable(html));

        expect(router.url).toBe('/agents');
    });

    it('leaves a key another control already handled, such as a grid opening its menu', async () => {
        await startAt('/agents');
        const control = editable('<div data-target></div>');
        control.addEventListener('keydown', (event) => event.preventDefault());

        await press('ArrowDown', {}, control);

        expect(router.url).toBe('/agents');
    });

    it('closes the account menu when it moves to another page', async () => {
        await startAt('/agents');
        fixture.nativeElement.querySelector('.user-avatar-btn').click();
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector('app-user-menu')).not.toBeNull();

        await press('ArrowDown');
        fixture.detectChanges();

        expect(router.url).toBe('/tools');
        expect(fixture.nativeElement.querySelector('app-user-menu')).toBeNull();
    });

    it('ignores the key while a dialog is open', async () => {
        await startAt('/agents');
        TestBed.inject(Dialog).open(StubDialogComponent);

        await press('ArrowDown');

        expect(router.url).toBe('/agents');
    });
});
