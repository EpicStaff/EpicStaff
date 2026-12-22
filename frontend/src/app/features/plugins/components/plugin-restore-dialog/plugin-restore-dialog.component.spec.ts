import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { PluginRestore } from '../../models/plugin-admin.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildPluginBackup, buildPluginRestore } from '../../testing/plugin-fixtures';
import { PluginRestoreDialogComponent, PluginRestoreDialogData } from './plugin-restore-dialog.component';

const DATA: PluginRestoreDialogData = {
    identifier: 'weather',
    pluginName: 'Weather',
    databaseName: 'plugin_weather',
    backup: buildPluginBackup({
        id: 62,
        file_name: '20261021T110100Z-u8-pre_upgrade.dump',
        version: '0.7.0',
        upgrade: { id: 8, to_version: '0.7.1' },
        created_at: '2026-10-21T11:01:00Z',
        restorable: true,
        not_restorable_reason: null,
    }),
    verificationPhrase: 'restore-weather',
};

describe('PluginRestoreDialogComponent', () => {
    let fixture: ComponentFixture<PluginRestoreDialogComponent>;
    let element: HTMLElement;
    let restoreBackup: Mock<(identifier: string, backupId: number, phrase: string) => Observable<PluginRestore>>;
    const dialogRef = {
        close: vi.fn(),
        keydownEvents: new Subject<KeyboardEvent>(),
        backdropClick: new Subject<MouseEvent>(),
    };

    function restoreButton(): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('footer button')).find(
            (button) => button.textContent?.trim() === 'Restore'
        )!;
    }

    function type(text: string): void {
        const input = element.querySelector<HTMLInputElement>('#plugin-restore-verification')!;
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.clearAllMocks();
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        dialogRef.keydownEvents = new Subject<KeyboardEvent>();
        restoreBackup = vi.fn(() => of(buildPluginRestore({ state: 'pending', step: null })));
        TestBed.configureTestingModule({
            imports: [PluginRestoreDialogComponent],
            providers: [
                { provide: DIALOG_DATA, useValue: DATA },
                { provide: DialogRef, useValue: dialogRef },
                { provide: PluginsAdminStorageService, useValue: { restoreBackup } },
            ],
        });
        fixture = TestBed.createComponent(PluginRestoreDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    it('restores only once the exact phrase is typed, sends it as typed and closes with the restore', () => {
        for (const near of ['', 'restore-weathe', 'Restore-weather', 'restore-weather ', ' restore-weather']) {
            type(near);
            expect(restoreButton().disabled, JSON.stringify(near)).toBe(true);
            restoreButton().click();
        }
        expect(restoreBackup).not.toHaveBeenCalled();

        type('restore-weather');
        restoreButton().click();
        fixture.detectChanges();

        expect(restoreBackup).toHaveBeenCalledWith('weather', 62, 'restore-weather');
        expect(dialogRef.close).toHaveBeenCalledWith(expect.objectContaining({ id: 4, state: 'pending' }));
    });

    it('stays open and can be tried again when the server refuses the restore', () => {
        restoreBackup.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: {
                            type: 'client_error',
                            errors: [{ code: 'restore_not_allowed', detail: 'Refused.', attr: null, context: null }],
                        },
                    })
            )
        );
        type('restore-weather');
        restoreButton().click();
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(element.querySelector('[role="alert"]')).not.toBeNull();
        expect(restoreButton().disabled).toBe(false);
    });
});
