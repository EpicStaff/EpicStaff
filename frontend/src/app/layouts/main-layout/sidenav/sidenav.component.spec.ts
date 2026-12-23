import { Dialog } from '@angular/cdk/dialog';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { GetMeResponse, ResourceCode } from '@shared/models';

import { GuidedTourService } from '../../../core/guided-tour';
import { AvailablePluginsStorageService } from '../../../features/plugins/services/available-plugins-storage.service';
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

@Component({ template: '' })
class StubDialogComponent {}

const USER = {
    id: 7,
    email: 'jane@example.com',
    display_name: 'Jane Doe',
    avatar_url: null,
    memberships: [{ organization: { id: 1, name: 'Acme' }, role: { name: 'Admin' } }],
} as unknown as GetMeResponse;

describe('LeftSidebarComponent page shortcuts', () => {
    let fixture: ComponentFixture<LeftSidebarComponent>;
    let router: Router;
    let hiddenResources: Set<ResourceCode>;
    let leaveFlowAllowed: boolean;
    let workspaceAllowed: boolean;
    let settingsAllowed: boolean;
    let config: { isSessionAuditEnabled: boolean; isUserAuditEnabled: boolean; isRealtimeEnabled: boolean };

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        hiddenResources = new Set();
        leaveFlowAllowed = true;
        workspaceAllowed = true;
        settingsAllowed = true;
        config = { isSessionAuditEnabled: false, isUserAuditEnabled: false, isRealtimeEnabled: true };
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: AvailablePluginsStorageService,
                    useValue: { plugins: signal([]), loadedOrgId: signal(1) },
                },
                provideRouter([
                    { path: 'workspace', children: [] },
                    { path: 'agents', children: [] },
                    { path: 'tools', children: [] },
                    { path: 'venvs', children: [] },
                    { path: 'storage', children: [] },
                    { path: 'flows', children: [] },
                    { path: 'flows/:id', children: [], canDeactivate: [() => leaveFlowAllowed] },
                    { path: 'chats', children: [] },
                    { path: 'approvals', children: [] },
                    { path: 'audit', children: [] },
                    { path: 'recycle-bin', children: [] },
                    { path: 'settings', children: [] },
                    { path: 'profile', children: [] },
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
                        canOpenDashboard: () => false,
                        resolveDefaultRoute: () => '/agents',
                        isSuperadmin: false,
                    },
                },
                {
                    provide: GuidedTourService,
                    useValue: { replayableTours: signal([]), activeTour: signal(null), start: vi.fn() },
                },
                { provide: ConfigService, useValue: config },
            ],
        });

        router = TestBed.inject(Router);
        fixture = TestBed.createComponent(LeftSidebarComponent);
        fixture.componentRef.setInput('width', 60);
        fixture.detectChanges();
    });

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        document.body.querySelectorAll('[data-test-editable]').forEach((element) => element.remove());
        localStorage.clear();
        sessionStorage.clear();
    });

    async function startAt(url: string): Promise<void> {
        await router.navigateByUrl(url);
        fixture.detectChanges();
    }

    async function pressAltArrow(code: 'ArrowUp' | 'ArrowDown', target: EventTarget = document.body): Promise<void> {
        target.dispatchEvent(
            new KeyboardEvent('keydown', { code, key: code, altKey: true, bubbles: true, cancelable: true })
        );
        await fixture.whenStable();
    }

    function editable(html: string): HTMLElement {
        const container = document.createElement('div');
        container.setAttribute('data-test-editable', '');
        container.innerHTML = html;
        document.body.appendChild(container);
        return container.querySelector<HTMLElement>('[data-target]')!;
    }

    /** A sidebar rendered after the test set the audit switches and permissions. */
    function renderedLink(label: string): Element | null {
        const sidebar = TestBed.createComponent(LeftSidebarComponent);
        sidebar.componentRef.setInput('width', 60);
        sidebar.detectChanges();
        return (sidebar.nativeElement as HTMLElement).querySelector(`.sidenav-nav-link[aria-label="${label}"]`);
    }

    /** The names of the links a sidebar rendered after the test set the switches and permissions shows. */
    function renderedLinkNames(): string[] {
        const sidebar = TestBed.createComponent(LeftSidebarComponent);
        sidebar.componentRef.setInput('width', 60);
        sidebar.detectChanges();
        return Array.from((sidebar.nativeElement as HTMLElement).querySelectorAll('a[href]')).map(
            (link) => link.getAttribute('aria-label') ?? link.textContent!.trim()
        );
    }

    it.each([
        { voice: true, shown: true },
        { voice: false, shown: false },
    ])('shows Agent Chats only while voice is on (voice on: $voice)', ({ voice, shown }) => {
        config.isRealtimeEnabled = voice;

        expect(renderedLinkNames().includes('Agent Chats')).toBe(shown);
    });

    // The Agents page has the tools; without agents it opens on them alone.
    it.each([
        { role: 'agents and tools', hidden: [] as ResourceCode[], link: null },
        { role: 'tools but not agents', hidden: [ResourceCode.Agents], link: '/agents' },
        { role: 'neither', hidden: [ResourceCode.Agents, ResourceCode.Tools], link: null },
    ])('for a user who may read $role, the Tools item leads to $link', ({ hidden, link }) => {
        hidden.forEach((resource) => hiddenResources.add(resource));
        const sidebar = TestBed.createComponent(LeftSidebarComponent);
        sidebar.componentRef.setInput('width', 60);
        sidebar.detectChanges();

        const item = (sidebar.nativeElement as HTMLElement).querySelector('.sidenav-nav-link[aria-label="Tools"]');

        expect(item?.getAttribute('href') ?? null).toBe(link);
    });

    it.each([
        {
            name: 'session audit on and readable',
            sessions: true,
            userActions: false,
            hidden: [] as ResourceCode[],
            shown: true,
        },
        {
            name: 'only user actions on and readable',
            sessions: false,
            userActions: true,
            hidden: [] as ResourceCode[],
            shown: true,
        },
        {
            name: 'both on but neither readable by the role',
            sessions: true,
            userActions: true,
            hidden: [ResourceCode.Audit, ResourceCode.UserAudit],
            shown: false,
        },
        { name: 'both switched off', sessions: false, userActions: false, hidden: [] as ResourceCode[], shown: false },
    ])(
        'shows the Audit item only when some audit tab may be opened: $name',
        ({ sessions, userActions, hidden, shown }) => {
            config.isSessionAuditEnabled = sessions;
            config.isUserAuditEnabled = userActions;
            hidden.forEach((resource) => hiddenResources.add(resource));

            expect(renderedLink('Audit') !== null).toBe(shown);
        }
    );

    it.each([
        { name: 'without Flows read', hidden: [ResourceCode.Flows], shown: true },
        { name: 'with Flows read', hidden: [] as ResourceCode[], shown: false },
    ])('shows the Approvals item only to a user $name', ({ hidden, shown }) => {
        hidden.forEach((resource) => hiddenResources.add(resource));

        expect(renderedLink('Approvals') !== null).toBe(shown);
    });

    it.each([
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

        await pressAltArrow(code);

        expect(router.url).toBe(expected);
    });

    it('goes through the router guards, so a flow with unsaved changes is not left', async () => {
        leaveFlowAllowed = false;
        await startAt('/flows/3');

        await pressAltArrow('ArrowDown');

        expect(router.url).toBe('/flows/3');
    });

    it.each([
        { name: 'an input', html: '<input data-target />' },
        { name: 'a textarea', html: '<textarea data-target></textarea>' },
        { name: 'a select', html: '<select data-target></select>' },
        { name: 'a contenteditable element', html: '<div contenteditable="true"><span data-target></span></div>' },
        { name: 'the code editor', html: '<div class="monaco-editor"><div data-target></div></div>' },
    ])('does not leave the page while the user types in $name', async ({ html }) => {
        await startAt('/agents');

        await pressAltArrow('ArrowDown', editable(html));

        expect(router.url).toBe('/agents');
    });

    it('does not leave the page while a dialog is open', async () => {
        await startAt('/agents');
        TestBed.inject(Dialog).open(StubDialogComponent);

        await pressAltArrow('ArrowDown');

        expect(router.url).toBe('/agents');
    });
});
