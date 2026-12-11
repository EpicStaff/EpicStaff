import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Subject } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { PluginGrant } from '../../models/plugin-admin.model';
import {
    PluginStoreInstalled,
    PluginStoreOrganization,
    PluginStoreOrganizationGrant,
    PluginStoreOrganizationStatus,
    PluginStorePendingReason,
} from '../../models/plugin-store.model';
import { PluginSuspendPreview } from '../../models/plugin-suspend-preview.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { buildErrorBody } from '../../testing/plugin-error-fixtures';
import { buildSuspendPreview } from '../../testing/plugin-fixtures';
import { buildStoreInstalled, buildStoreOrganization } from '../../testing/plugin-store-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import { PluginStoreAddDialogData } from '../plugin-store-add-dialog/plugin-store-add-dialog.component';
import { PluginSuspendDialogData } from '../plugin-suspend-dialog/plugin-suspend-dialog.component';
import { PluginStoreOrganizationPanelComponent } from './plugin-store-organization-panel.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const REQUESTS_URL = '/api/plugins/weather/organization/requests/';

/** The dialogs: records what each was opened with, and closes when the test says so. */
class FakePluginDialogs {
    readonly added: PluginStoreAddDialogData[] = [];
    readonly suspended: PluginSuspendDialogData<PluginStoreOrganization>[] = [];
    readonly closed = new Subject<PluginStoreOrganization | undefined>();

    openAddToOrganization(data: PluginStoreAddDialogData): Subject<PluginStoreOrganization | undefined> {
        this.added.push(data);
        return this.closed;
    }

    openSuspend(data: PluginSuspendDialogData<PluginStoreOrganization>): Subject<PluginStoreOrganization | undefined> {
        this.suspended.push(data);
        return this.closed;
    }
}

function grant(overrides: Partial<PluginStoreOrganizationGrant> = {}): PluginStoreOrganizationGrant {
    return { state: 'active', suspension_cause: null, suspended_at: null, purge_after: null, ...overrides };
}

describe('PluginStoreOrganizationPanelComponent', () => {
    let fixture: ComponentFixture<PluginStoreOrganizationPanelComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogs: FakePluginDialogs;
    let toasts: string[];
    let changes: PluginStoreOrganization[];
    let reloads: number;
    let memberOrgId: number;
    let activeOrgId: WritableSignal<number | null>;

    interface PanelInputs {
        status: PluginStoreOrganizationStatus | null;
        organization: PluginStoreOrganization | null;
        installed: PluginStoreInstalled | null;
    }

    function render(inputs: Partial<PanelInputs> = {}): void {
        const organization = inputs.organization === undefined ? buildStoreOrganization() : inputs.organization;
        fixture = TestBed.createComponent(PluginStoreOrganizationPanelComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        fixture.componentRef.setInput('pluginName', 'Weather');
        fixture.componentRef.setInput('listingSource', { id: 4, name: 'Acme market' });
        fixture.componentRef.setInput('status', inputs.status === undefined ? organization?.status : inputs.status);
        fixture.componentRef.setInput('organization', organization);
        fixture.componentRef.setInput(
            'installed',
            inputs.installed === undefined ? buildStoreInstalled() : inputs.installed
        );
        fixture.componentInstance.changed.subscribe((changed) => changes.push(changed));
        fixture.componentInstance.reloadRequested.subscribe(() => reloads++);
        fixture.detectChanges();
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function buttonLabels(): string[] {
        return Array.from(element.querySelectorAll('button')).map((button) => text(button));
    }

    function button(label: string): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        )!;
    }

    function notes(): string[] {
        return Array.from(element.querySelectorAll('.org-panel__note')).map((note) => text(note));
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogs = new FakePluginDialogs();
        toasts = [];
        changes = [];
        reloads = 0;
        memberOrgId = 3;
        activeOrgId = signal<number | null>(3);
        TestBed.configureTestingModule({
            imports: [PluginStoreOrganizationPanelComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PluginDialogsService, useValue: dialogs },
                { provide: ToastService, useValue: { success: (message: string) => toasts.push(message) } },
                { provide: ActiveOrgService, useValue: { activeOrgId } },
                {
                    provide: ProfileService,
                    useValue: {
                        currentUserSignal: () => ({
                            memberships: [{ organization: { id: memberOrgId, name: 'Acme' } }],
                        }),
                    },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        http.verify();
    });

    describe('what it shows', () => {
        it.each<[string, Partial<PluginStoreOrganization>, string, string | null]>([
            ['available', { status: 'available' }, 'Available', null],
            ['added', { status: 'added', grant: grant() }, 'Added', null],
            ['being added', { status: 'added', grant: grant({ state: 'granting' }) }, 'Added', 'Being added…'],
            [
                'setup failed',
                { status: 'added', grant: grant({ state: 'install_failed' }) },
                'Added',
                'Setup failed — ask your SuperAdmin',
            ],
            [
                'removed by the organization',
                {
                    status: 'suspended',
                    grant: grant({
                        state: 'suspended',
                        suspension_cause: 'organization',
                        suspended_at: '2026-10-21T12:00:00Z',
                        purge_after: '2026-11-20T12:00:00Z',
                    }),
                },
                'Suspended',
                'Removed — data kept until Nov 20, 2026',
            ],
            [
                'suspended by a SuperAdmin',
                { status: 'suspended', grant: grant({ state: 'suspended', suspension_cause: 'grant' }) },
                'Suspended',
                'Suspended by a SuperAdmin',
            ],
            [
                'suspended by an uninstall',
                { status: 'suspended', grant: grant({ state: 'suspended', suspension_cause: 'uninstall' }) },
                'Suspended',
                'Plugin uninstalled',
            ],
            [
                'its data being deleted',
                { status: 'suspended', grant: grant({ state: 'purging', suspension_cause: 'organization' }) },
                'Suspended',
                'Deleting data',
            ],
            [
                'revoked',
                {
                    status: 'revoked',
                    grant: grant(),
                    revocation: { reason: 'Leaks the API key.', replacement_version: '1.2.1' },
                },
                'Revoked by market',
                null,
            ],
        ])('%s', (_case, overrides, badge, state) => {
            render({ organization: buildStoreOrganization({ actions: [], ...overrides }) });

            expect(text(element.querySelector('.org-panel__title'))).toBe('In Acme');
            expect(text(element.querySelector('app-plugin-badge'))).toBe(badge);
            expect(
                element.querySelector('.org-panel__state') ? text(element.querySelector('.org-panel__state')) : null
            ).toBe(state);
        });

        it('says which source revoked the version, why, and what replaces it, as text', () => {
            render({
                organization: buildStoreOrganization({
                    status: 'revoked',
                    actions: [],
                    grant: grant(),
                    revocation: { reason: '<b>Leaks</b> the key.', replacement_version: '1.2.1' },
                }),
            });

            const note = element.querySelector('.org-panel__note--danger')!;
            expect(note.querySelector('b')).toBeNull();
            expect(text(note)).toBe('Revoked by Acme market: <b>Leaks</b> the key. Version 1.2.1 replaces it.');
        });

        it.each<[PluginStorePendingReason, string]>([
            ['upgrading', 'Version 1.3.0 is on its way'],
            ['upgrade_failed', 'Moving to version 1.3.0 failed — ask your SuperAdmin'],
            ['installs_automatically', 'Version 1.3.0 installs automatically on a coming sync'],
            ['awaiting_superadmin', 'Version 1.3.0 waits for your SuperAdmin'],
        ])('says why a newer version is pending: %s', (reason, note) => {
            render({
                organization: buildStoreOrganization({
                    status: 'update_pending',
                    actions: [],
                    grant: grant(),
                    pending_version: '1.3.0',
                    pending_reason: reason,
                }),
            });

            expect(text(element.querySelector('app-plugin-badge'))).toBe('Update pending');
            expect(text(element.querySelector('.org-panel__pending'))).toBe(note);
        });

        it('says a newer version is pending whatever the status, also before the organization has the plugin', () => {
            render({
                organization: buildStoreOrganization({
                    pending_version: '1.3.0',
                    pending_reason: 'awaiting_superadmin',
                }),
            });

            expect(text(element.querySelector('app-plugin-badge'))).toBe('Available');
            expect(text(element.querySelector('.org-panel__pending'))).toBe('Version 1.3.0 waits for your SuperAdmin');
        });

        it.each<[string, PluginStoreOrganizationGrant]>([
            ['suspended', grant({ state: 'suspended', suspension_cause: 'organization' })],
            ['deleting its data', grant({ state: 'purging', suspension_cause: 'organization' })],
        ])('says nothing is pending for a grant %s (the server sends no pending version then)', (_case, suspended) => {
            render({
                organization: buildStoreOrganization({
                    status: 'suspended',
                    actions: [],
                    grant: suspended,
                    pending_version: null,
                    pending_reason: null,
                }),
            });

            expect(text(element.querySelector('app-plugin-badge'))).toBe('Suspended');
            expect(element.querySelector('.org-panel__pending')).toBeNull();
        });

        it('says nothing is pending without a pending version', () => {
            render({ organization: buildStoreOrganization({ status: 'added', grant: grant() }) });

            expect(element.querySelector('.org-panel__pending')).toBeNull();
        });

        it.each<[string, PluginStoreOrganization['actions'], string[]]>([
            ['add', ['add'], ['Add to organization…']],
            ['remove', ['remove'], ['Remove from organization…']],
            [
                'add back and remove, in the server order',
                ['resume', 'remove'],
                ['Add back…', 'Remove from organization…'],
            ],
            ['request', ['request'], ['Request']],
            ['nothing', [], []],
        ])('offers exactly the actions the server allows: %s', (_case, actions, labels) => {
            render({ organization: buildStoreOrganization({ actions }) });

            expect(buttonLabels()).toEqual(labels);
        });

        it('leaves out an action it does not know', () => {
            render({
                organization: buildStoreOrganization({
                    actions: ['transfer', 'request'] as unknown as PluginStoreOrganization['actions'],
                }),
            });

            expect(buttonLabels()).toEqual(['Request']);
        });

        it('says which access the role lacks when it cannot add the plugin, a type it cannot name as sent', () => {
            render({
                organization: buildStoreOrganization({
                    actions: [],
                    add_blocked: { code: 'access_exceeds_role', resource_types: ['secrets', 'voice'] },
                }),
            });

            expect(notes()).toEqual([
                "This plugin needs access your role doesn't have (Secrets, voice); ask a SuperAdmin.",
            ]);
        });

        it.each([
            [
                'email_unavailable' as const,
                "Email isn't set up on this EpicStaff, so requests can't be sent; ask your SuperAdmin.",
            ],
            ['no_recipient' as const, 'Your organization has no admin with an email address.'],
        ])('says why nobody can request it: %s', (code, note) => {
            render({ organization: buildStoreOrganization({ actions: [], request_blocked: { code } }) });

            expect(notes()).toEqual([note]);
        });

        it.each([
            [true, 'You asked on Nov 18, 2026; you can ask again on Nov 25, 2026.'],
            [
                false,
                "You asked on Nov 18, 2026; you can ask again on Nov 25, 2026. Your organization's admins were already " +
                    'told about this plugin today.',
            ],
        ])('says when the caller asked last and may ask again (admins emailed: %s)', (notified, note) => {
            render({
                organization: buildStoreOrganization({
                    actions: [],
                    request: {
                        requested_at: '2026-11-18T12:00:00Z',
                        next_request_at: '2026-11-25T12:00:00Z',
                        notified,
                    },
                }),
            });

            expect(notes()).toEqual([note]);
        });

        it('names no organization the caller is not a member of (a SuperAdmin working in it)', () => {
            memberOrgId = 8;
            render();

            expect(text(element.querySelector('.org-panel__title'))).toBe('In your organization');
        });
    });

    describe('the same plugin id in two sources', () => {
        it('links to the listing of the source the plugin is installed from, naming it', () => {
            render({
                status: 'unavailable',
                organization: null,
                installed: buildStoreInstalled({ market_source_id: 9, market_source_name: 'Beacon market' }),
            });

            expect(notes()).toEqual([
                'Installed from Beacon market. Open that listing to add or request it for your organization.',
            ]);
            expect(element.querySelector('.org-panel__note a')!.getAttribute('href')).toBe('/plugin-store/9/weather');
            expect(element.querySelector('app-plugin-badge')).toBeNull();
            expect(buttonLabels()).toEqual([]);
        });

        it.each<[string, Partial<PanelInputs>]>([
            ['not installed', { status: 'unavailable', organization: null, installed: null }],
            [
                'uploaded',
                {
                    status: 'unavailable',
                    organization: null,
                    installed: buildStoreInstalled({ market_source_id: null, market_source_name: null }),
                },
            ],
            [
                'uninstalled from the other source',
                {
                    status: 'unavailable',
                    organization: null,
                    installed: buildStoreInstalled({
                        market_source_id: 9,
                        market_source_name: 'Beacon market',
                        state: 'uninstalling',
                    }),
                },
            ],
            ['outside any organization', { status: null, organization: null }],
        ])('shows nothing when the plugin is %s', (_case, inputs) => {
            render(inputs);

            expect(element.querySelector('.org-panel')).toBeNull();
        });
    });

    describe('adding', () => {
        it.each([
            ['add' as const, 'Add to organization…'],
            ['resume' as const, 'Add back…'],
        ])('%s opens the add dialog with the release the organization gets', (kind, label) => {
            const organization = buildStoreOrganization({ actions: [kind] });
            render({ organization });

            button(label).click();

            expect(dialogs.added).toEqual([
                {
                    kind,
                    identifier: 'weather',
                    pluginName: 'Weather',
                    organizationName: 'Acme',
                    release: organization.installed_release,
                },
            ]);
        });

        it.each<[string, PluginStoreOrganizationGrant, string]>([
            ['added', grant(), 'Weather is in Acme.'],
            ['being added', grant({ state: 'granting' }), 'Weather is being added to Acme.'],
        ])('hands the page the plugin once %s, and says so', (_case, addedGrant, toast) => {
            render();
            const added = buildStoreOrganization({ status: 'added', actions: ['remove'], grant: addedGrant });

            button('Add to organization…').click();
            dialogs.closed.next(added);

            expect(changes).toEqual([added]);
            expect(toasts).toEqual([toast]);
            expect(reloads).toBe(0);
        });

        it('asks the page to load again when the dialog is dismissed: it may have been refused', () => {
            render();

            button('Add to organization…').click();
            dialogs.closed.next(undefined);

            expect(changes).toEqual([]);
            expect(toasts).toEqual([]);
            expect(reloads).toBe(1);
        });
    });

    describe('removing', () => {
        it("opens the shared suspend dialog with the organization's removal preview and removal", () => {
            render({ organization: buildStoreOrganization({ status: 'added', grant: grant(), actions: ['remove'] }) });

            button('Remove from organization…').click();

            const data = dialogs.suspended[0];
            expect([data.kind, data.pluginName, data.organizationName]).toEqual(['remove', 'Weather', 'Acme']);

            let preview: PluginSuspendPreview | undefined;
            data.loadPreview().subscribe((value) => (preview = value));
            const previewRequest = http.expectOne('/api/plugins/weather/organization/removal-preview/');
            expect(previewRequest.request.method).toBe('GET');
            previewRequest.flush(buildSuspendPreview());
            expect(preview).toEqual(buildSuspendPreview());

            const removed = buildStoreOrganization({ status: 'suspended', actions: ['resume'] });
            let answer: PluginStoreOrganization | PluginGrant | undefined;
            data.suspend().subscribe((value) => (answer = value));
            const removeRequest = http.expectOne('/api/plugins/weather/organization/remove/');
            expect(removeRequest.request.method).toBe('POST');
            removeRequest.flush(removed);
            expect(answer).toEqual(removed);
        });

        it('hands the page the plugin once removed, and says so', () => {
            render({ organization: buildStoreOrganization({ status: 'added', grant: grant(), actions: ['remove'] }) });
            const removed = buildStoreOrganization({ status: 'suspended', actions: ['resume'] });

            button('Remove from organization…').click();
            dialogs.closed.next(removed);

            expect(changes).toEqual([removed]);
            expect(toasts).toEqual(['Weather is removed from Acme.']);
        });
    });

    describe('requesting', () => {
        function confirmRequest(): void {
            button('Request').click();
            fixture.detectChanges();
        }

        beforeEach(() => render({ organization: buildStoreOrganization({ actions: ['request'] }) }));

        it('asks first, saying what the admins will see, and sends nothing on Cancel', () => {
            confirmRequest();

            expect(text(element.querySelector('.org-panel__confirm p'))).toBe(
                "Email your organization's admins asking them to add Weather? They'll see your name and email."
            );
            expect(buttonLabels()).toEqual(['Send request', 'Cancel']);

            button('Cancel').click();
            fixture.detectChanges();

            expect(buttonLabels()).toEqual(['Request']);
        });

        it.each([
            [true, "Your organization's admins were asked to add Weather."],
            [false, 'Your request for Weather is recorded.'],
        ])('sends the request and hands the page the answer (admins emailed: %s)', (notified, toast) => {
            confirmRequest();
            button('Send request').click();
            fixture.detectChanges();
            expect(button('Sending…').disabled).toBe(true);

            const answered = buildStoreOrganization({
                actions: [],
                request: { requested_at: '2026-11-18T12:00:00Z', next_request_at: '2026-11-25T12:00:00Z', notified },
            });
            const request = http.expectOne(REQUESTS_URL);
            expect(request.request.method).toBe('POST');
            request.flush(answered);
            fixture.detectChanges();

            expect(changes).toEqual([answered]);
            expect(toasts).toEqual([toast]);
            expect(element.querySelector('.org-panel__confirm')).toBeNull();
        });

        it.each([
            [
                'the wait for this plugin',
                'You asked for this plugin on 2026-11-18 12:00 UTC. You can ask again from 2026-11-25 12:00 UTC.',
            ],
            [
                'the daily limit',
                'You can send at most 10 plugin requests a day. You can send the next one from 2026-11-21 09:00 UTC.',
            ],
        ])("says a request came too soon (%s) in the server's words alone, which say when", (_case, message) => {
            confirmRequest();
            button('Send request').click();
            http.expectOne(REQUESTS_URL).flush(
                buildErrorBody('plugin_request_too_soon', message, {
                    context: { next_request_at: '2026-11-25T12:00:00Z' },
                }),
                { status: 429, statusText: 'Too Many Requests' }
            );
            fixture.detectChanges();

            expect(text(element.querySelector('[role="alert"]'))).toBe(message);
            expect(changes).toEqual([]);
            expect(reloads).toBe(1);
        });

        it('keeps the refusal shown once the page has loaded the plugin again', () => {
            confirmRequest();
            button('Send request').click();
            http.expectOne(REQUESTS_URL).flush(buildErrorBody('plugin_request_too_soon', 'Too soon.'), {
                status: 429,
                statusText: 'Too Many Requests',
            });
            fixture.componentRef.setInput('organization', buildStoreOrganization({ actions: [] }));
            fixture.detectChanges();

            expect(text(element.querySelector('[role="alert"]'))).toBe('Too soon.');
        });

        it.each([
            ['plugin_request_email_unavailable', 503, 1],
            ['plugin_request_not_delivered', 502, 0],
            ['plugin_request_not_needed', 409, 1],
        ] as const)('says why a request was refused with %s', (code, status, expectedReloads) => {
            confirmRequest();
            button('Send request').click();
            http.expectOne(REQUESTS_URL).flush(buildErrorBody(code, 'Refused.'), { status, statusText: '' });
            fixture.detectChanges();

            expect(text(element.querySelector('[role="alert"]'))).toBe(PLUGIN_ERROR_MESSAGES[code]);
            expect(reloads).toBe(expectedReloads);
            // The member can try again from the button the server still offers.
            expect(buttonLabels()).toEqual(['Request']);
        });
    });

    describe('the keyboard focus', () => {
        function focused(): Element | null {
            return document.activeElement;
        }

        function heading(): HTMLElement {
            return element.querySelector<HTMLElement>('.org-panel__title')!;
        }

        function nativeButton(label: string): HTMLButtonElement {
            return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
                (candidate) => text(candidate) === label
            )!;
        }

        function settle(): void {
            fixture.detectChanges();
            TestBed.tick();
        }

        it('moves onto Send request when the request asks first, and back to the heading on Cancel', () => {
            render({ organization: buildStoreOrganization({ actions: ['request'] }) });

            nativeButton('Request').click();
            settle();
            expect(focused()).toBe(nativeButton('Send request'));

            nativeButton('Cancel').click();
            settle();
            expect(focused()).toBe(heading());
            expect(heading().getAttribute('tabindex')).toBe('-1');
        });

        it.each([
            ['sent', 201],
            ['refused', 503],
        ])('returns to the heading once the request is %s', (_case, status) => {
            render({ organization: buildStoreOrganization({ actions: ['request'] }) });
            nativeButton('Request').click();
            settle();

            nativeButton('Send request').click();
            const request = http.expectOne(REQUESTS_URL);
            if (status === 201) request.flush(buildStoreOrganization({ actions: [] }));
            else
                request.flush(
                    buildErrorBody('plugin_request_email_unavailable', 'Email is not set up.', {
                        type: 'server_error',
                    }),
                    { status, statusText: '' }
                );
            settle();

            expect(focused()).toBe(heading());
        });

        it.each([
            ['goes through', buildStoreOrganization({ status: 'added', actions: ['remove'] })],
            ['is dismissed', undefined],
        ])('returns to the heading after a dialog that %s, whose button may be gone', (_case, result) => {
            render();
            nativeButton('Add to organization…').click();

            dialogs.closed.next(result);
            settle();

            expect(focused()).toBe(heading());
        });
    });

    describe('switching the organization worked in', () => {
        it('drops a pending confirmation', () => {
            render({ organization: buildStoreOrganization({ actions: ['request'] }) });
            button('Request').click();
            fixture.detectChanges();
            expect(element.querySelector('.org-panel__confirm')).not.toBeNull();

            activeOrgId.set(5);
            fixture.detectChanges();

            expect(element.querySelector('.org-panel__confirm')).toBeNull();
            expect(buttonLabels()).toEqual(['Request']);
        });

        it('drops the last refusal', () => {
            render({ organization: buildStoreOrganization({ actions: ['request'] }) });
            button('Request').click();
            fixture.detectChanges();
            button('Send request').click();
            http.expectOne(REQUESTS_URL).flush(
                buildErrorBody('plugin_request_not_delivered', 'Not sent.', { type: 'server_error' }),
                { status: 502, statusText: '' }
            );
            fixture.detectChanges();
            expect(element.querySelector('[role="alert"]')).not.toBeNull();

            activeOrgId.set(5);
            fixture.detectChanges();

            expect(element.querySelector('[role="alert"]')).toBeNull();
        });

        it('drops them for another plugin too', () => {
            render({ organization: buildStoreOrganization({ actions: ['request'] }) });
            button('Request').click();
            fixture.detectChanges();

            fixture.componentRef.setInput('identifier', 'atlas');
            fixture.detectChanges();

            expect(element.querySelector('.org-panel__confirm')).toBeNull();
        });
    });
});
