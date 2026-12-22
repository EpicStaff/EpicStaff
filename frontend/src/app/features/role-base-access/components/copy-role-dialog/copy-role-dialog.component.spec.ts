import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GetRoleResponse } from '@shared/models';
import { Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { RolesService } from '../../services/admin/roles.service';
import { CopyRoleDialogComponent, CopyRoleDialogData } from './copy-role-dialog.component';

// jsdom has no ResizeObserver; the overflow tooltips of the shell and its buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const SOURCE: GetRoleResponse = {
    id: 4,
    name: 'Reviewer',
    description: null,
    is_built_in: false,
    scope: 'org',
    org_id: 1,
    org: { id: 1, name: 'Acme' },
    assigned_count: 0,
    permissions: [],
};

describe('CopyRoleDialogComponent closing', () => {
    let fixture: ComponentFixture<CopyRoleDialogComponent>;
    let dialogRef: {
        close: ReturnType<typeof vi.fn>;
        disableClose: boolean;
        keydownEvents: Subject<KeyboardEvent>;
        backdropClick: Subject<MouseEvent>;
    };

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), disableClose: false, keydownEvents: new Subject(), backdropClick: new Subject() };
        const data: CopyRoleDialogData = { source: SOURCE };
        TestBed.configureTestingModule({
            imports: [CopyRoleDialogComponent],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
                {
                    provide: PermissionsService,
                    useValue: { isSuperadmin: false, orgsWith: () => [{ id: 1, name: 'Acme' }] },
                },
                // The fresh copy of the source never arrives: the duplication stays under way.
                { provide: RolesService, useValue: { getRoleById: () => new Subject<GetRoleResponse>() } },
                { provide: OrganizationsStorageService, useValue: {} },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
        fixture = TestBed.createComponent(CopyRoleDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function pressEscape(): void {
        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
    }

    it('ignores a backdrop click, so a stray click keeps the typed name, and closes with nothing on Escape', () => {
        dialogRef.backdropClick.next(new MouseEvent('click'));
        // Otherwise the CDK would close it on the backdrop by itself.
        expect(dialogRef.disableClose).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();

        pressEscape();

        expect(dialogRef.close.mock.calls).toEqual([[undefined]]);
    });

    it('does not close on Escape while the role is being duplicated', () => {
        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('footer button'))
            .find((button) => button.textContent?.trim() === 'Duplicate')!
            .click();
        fixture.detectChanges();

        pressEscape();

        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
