import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';
import { Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { PluginStoreOrganization } from '../../models/plugin-store.model';
import { buildErrorBody } from '../../testing/plugin-error-fixtures';
import { buildStoreInstalledRelease, buildStoreOrganization } from '../../testing/plugin-store-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import {
    PluginStoreAddDialogComponent,
    PluginStoreAddDialogData,
    PluginStoreAddDialogKind,
} from './plugin-store-add-dialog.component';

@Component({ template: '' })
class StubPageComponent {}

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const ADD_URL = '/api/plugins/weather/organization/';
const RESUME_URL = '/api/plugins/weather/organization/resume/';
const ADDED = buildStoreOrganization({ status: 'added', actions: ['remove'], grant: null });

describe('PluginStoreAddDialogComponent', () => {
    let fixture: ComponentFixture<PluginStoreAddDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: {
        close: Mock<(result?: PluginStoreOrganization) => void>;
        disableClose: boolean;
        keydownEvents: Subject<KeyboardEvent>;
        backdropClick: Subject<MouseEvent>;
    };
    let canEditRoles: boolean;

    function render(overrides: Partial<PluginStoreAddDialogData> = {}): void {
        const data: PluginStoreAddDialogData = {
            kind: 'add',
            identifier: 'weather',
            pluginName: 'Weather',
            organizationName: 'Acme',
            release: buildStoreInstalledRelease(),
            ...overrides,
        };
        TestBed.overrideProvider(DIALOG_DATA, { useValue: data });
        fixture = TestBed.createComponent(PluginStoreAddDialogComponent);
        http = TestBed.inject(HttpTestingController);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function button(label: string): HTMLButtonElement | undefined {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        );
    }

    /** A cell's text; the parts of a cell made of several (a permission and what it allows) apart. */
    function cellText(cell: Element): string {
        const parts = Array.from(cell.querySelectorAll('span'));
        return parts.length > 0 ? parts.map((part) => text(part)).join(' ') : text(cell);
    }

    /** The rows of the table under the subheading `title`, its cells joined by " | ". */
    function tableRows(title: string): string[] {
        const heading = Array.from(element.querySelectorAll('h3')).find((candidate) => text(candidate) === title)!;
        return Array.from(heading.nextElementSibling!.querySelectorAll('tbody tr')).map((row) =>
            Array.from(row.querySelectorAll('th, td'))
                .map((cell) => cellText(cell))
                .join(' | ')
        );
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        canEditRoles = false;
        dialogRef = {
            close: vi.fn(),
            disableClose: false,
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
        TestBed.configureTestingModule({
            imports: [PluginStoreAddDialogComponent],
            providers: [
                provideRouter([{ path: 'workspace/roles', component: StubPageComponent }]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: DIALOG_DATA, useValue: null },
                { provide: DialogRef, useValue: dialogRef },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            canEditRoles && resource === ResourceCode.Roles && action === ActionCode.Update,
                    },
                },
            ],
        });
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        http.verify();
    });

    it('says which version the organization gets and what it may do there', () => {
        render();

        expect(text(element.querySelector('h2.dialog-shell__title'))).toBe('Add Weather to Acme');
        expect(text(element.querySelector('.add__summary'))).toBe(
            'Acme gets Weather 1.2.0, the version this EpicStaff runs. Here is what it may do there.'
        );
        expect(Array.from(element.querySelectorAll('.add__warnings li')).map((item) => text(item))).toEqual([
            'Can change secrets.',
        ]);
        expect(tableRows('Access to EpicStaff')).toEqual([
            'Flows | View | Runs the forecast flow.',
            'Secrets | Edit | Stores the weather service token.',
        ]);
        expect(tableRows('Outbound hosts')).toEqual(['api.weather.example | Fetches the forecasts.']);
        expect(text(element)).toContain('No database of its own');
    });

    it("shows which built-in role gets each permission for people, as the manifest's defaults set it", () => {
        render();

        expect(tableRows('Permissions for people')).toEqual([
            'View See the forecasts. | Yes | Yes | Yes',
            'Edit Change the places. | Yes | No | No',
        ]);
    });

    it('shows the market text as text, never as markup', () => {
        render({
            release: buildStoreInstalledRelease({
                warnings: [{ code: 'x', message: '<img src="x" onerror="alert(1)">' }],
            }),
        });

        const warning = element.querySelector('.add__warnings li')!;
        expect(warning.querySelector('img')).toBeNull();
        expect(text(warning)).toBe('<img src="x" onerror="alert(1)">');
    });

    describe('custom roles', () => {
        it('links whoever may edit roles to the Roles matrix, closing the dialog on the way', () => {
            canEditRoles = true;
            render();

            const link = element.querySelector<HTMLAnchorElement>('.add__roles a')!;
            expect(text(element.querySelector('.add__roles'))).toBe(
                'Built-in roles get these defaults, which no organization can change. Custom roles get no access ' +
                    'until you set it in Roles.'
            );
            expect(link.getAttribute('href')).toBe('/workspace/roles');

            link.click();

            expect(dialogRef.close).toHaveBeenCalledWith();
        });

        it('links nobody else there', () => {
            render();

            expect(element.querySelector('.add__roles a')).toBeNull();
            expect(text(element.querySelector('.add__roles'))).toContain(
                'Custom roles get no access until someone who can edit roles sets it in Roles.'
            );
        });
    });

    it.each<[PluginStoreAddDialogKind, string, string, string]>([
        ['add', 'Add Weather to Acme', 'Add to organization', ADD_URL],
        ['resume', 'Add Weather back to Acme', 'Add back', RESUME_URL],
    ])('%s: confirms, and closes with the plugin as the organization has it now', (kind, title, label, url) => {
        render({ kind });
        expect(text(element.querySelector('h2.dialog-shell__title'))).toBe(title);

        button(label)!.click();
        fixture.detectChanges();
        expect(button('Adding…')!.disabled).toBe(true);
        const request = http.expectOne(url);
        expect(request.request.method).toBe('POST');
        request.flush(ADDED);

        expect(dialogRef.close).toHaveBeenCalledWith(ADDED);
    });

    it('confirms on Enter', () => {
        render();

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Enter' }));

        http.expectOne(ADD_URL).flush(ADDED);
        expect(dialogRef.close).toHaveBeenCalledWith(ADDED);
    });

    it.each([
        ['permission_escalation_denied', 403],
        ['plugin_already_granted', 409],
        ['grant_suspended_by_superadmin', 409],
    ] as const)('stays open with the reason when it is refused with %s', (code, status) => {
        render();

        button('Add to organization')!.click();
        http.expectOne(ADD_URL).flush(buildErrorBody(code, 'Refused.'), { status, statusText: '' });
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(text(element.querySelector('[role="alert"]'))).toBe(PLUGIN_ERROR_MESSAGES[code]);
        expect(button('Add to organization')!.disabled).toBe(false);
    });

    it('closes without a request on Cancel and Escape, but not on a backdrop click nor while the request is under way', () => {
        render();

        // A stray click next to the dialog keeps what was typed.
        dialogRef.backdropClick.next(new MouseEvent('click'));
        // Otherwise the CDK would close it on the backdrop by itself.
        expect(dialogRef.disableClose).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();

        button('Cancel')!.click();
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(dialogRef.close).toHaveBeenCalledTimes(2);

        button('Add to organization')!.click();
        fixture.detectChanges();
        button('Cancel')!.click();
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape' }));
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Enter' }));
        expect(dialogRef.close).toHaveBeenCalledTimes(2);

        http.expectOne(ADD_URL).flush(ADDED);
    });
});
