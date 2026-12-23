import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GetRoleResponse } from '@shared/models';
import { EMPTY, of } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { CopyRoleDialogComponent } from './copy-role-dialog.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const ORG_A = { id: 1, name: 'Org A' };
const ORG_B = { id: 2, name: 'Org B' };
const NOTE = 'Per-item rules are not copied to another organization.';

const SOURCE: GetRoleResponse = {
    id: 7,
    name: 'Forecasters',
    description: 'Reads the weather.',
    is_built_in: false,
    scope: 'org',
    org_id: ORG_A.id,
    org: ORG_A,
    assigned_count: 0,
    permissions: [],
};

describe('CopyRoleDialogComponent', () => {
    let fixture: ComponentFixture<CopyRoleDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock; keydownEvents: typeof EMPTY };
    let toast: { success: Mock; error: Mock };

    /** The only organization the admin may create roles in is preselected as the target. */
    function render(creatableOrgs: { id: number; name: string }[], source: GetRoleResponse = SOURCE): void {
        TestBed.configureTestingModule({
            imports: [CopyRoleDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { source } },
                {
                    provide: PermissionsService,
                    useValue: { active: signal(null), isSuperadmin: false, orgsWith: () => creatableOrgs },
                },
                { provide: OrganizationsStorageService, useValue: { getOrganizations: () => of([]) } },
                { provide: ToastService, useValue: toast },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CopyRoleDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    function clickDuplicate(): void {
        Array.from(element.querySelectorAll<HTMLButtonElement>('.dialog-shell__footer button'))
            .find((button) => button.textContent?.trim() === 'Duplicate')!
            .click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), keydownEvents: EMPTY };
        toast = { success: vi.fn(), error: vi.fn() };
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    it.each([
        { name: 'Forecasters', proposed: 'Forecasters (Copy)' },
        // The longest name a role may have: shortened so the proposal stays within the 50-character limit.
        { name: 'F'.repeat(50), proposed: `${'F'.repeat(42)}… (Copy)` },
    ])('proposes "$proposed" as the name of the copy of "$name"', ({ name, proposed }) => {
        render([ORG_A], { ...SOURCE, name });

        expect(element.querySelector<HTMLInputElement>('input[aria-label="Name"]')!.value).toBe(proposed);
    });

    it.each([
        { target: 'the same organization', orgs: [ORG_A], noted: false },
        { target: 'another organization', orgs: [ORG_B], noted: true },
    ])('says per-item rules stay behind only for $target', ({ orgs, noted }) => {
        render(orgs);

        expect(element.querySelector('.note')?.textContent?.trim()).toBe(noted ? NOTE : undefined);
    });

    it.each([
        { org: ORG_A, copied: true, message: 'Role duplicated' },
        {
            org: ORG_B,
            copied: false,
            message: 'Role duplicated. Per-item rules were not copied to another organization.',
        },
    ])(
        'duplicates into $org.name in the backend and says whether the rules were copied',
        ({ org, copied, message }) => {
            render([org]);

            clickDuplicate();
            const request = http.expectOne('http://api/admin/roles/7/duplicate/');
            expect(request.request.body).toEqual({
                name: 'Forecasters (Copy)',
                description: 'Reads the weather.',
                org_id: org.id,
            });
            const copy = { ...SOURCE, id: 8, org_id: org.id, org, entity_permissions_copied: copied };
            request.flush(copy);

            expect(toast.success).toHaveBeenCalledWith(message);
            expect(dialogRef.close).toHaveBeenCalledWith(copy);
        }
    );
});
