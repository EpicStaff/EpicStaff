import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { PluginDetail } from '../../models/plugin-admin.model';
import { PluginPurgePreview } from '../../models/plugin-purge-preview.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildPluginDetail, buildPluginPurgePreview } from '../../testing/plugin-fixtures';
import { PluginUninstallDialogComponent, PluginUninstallDialogData } from './plugin-uninstall-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const UNINSTALLED: PluginDetail = buildPluginDetail({
    state: 'uninstalling',
    allowed_actions: ['reinstall', 'purge'],
    uninstall_requested_at: '2026-10-21T09:00:00Z',
    purge_after: '2026-11-20T09:00:00Z',
});

describe('PluginUninstallDialogComponent', () => {
    let fixture: ComponentFixture<PluginUninstallDialogComponent>;
    let element: HTMLElement;
    let storage: {
        getPluginPurgePreview: Mock<(identifier: string) => Observable<PluginPurgePreview>>;
        uninstallPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
    };
    let dialogRef: {
        close: Mock<(result?: PluginDetail) => void>;
        keydownEvents: Subject<KeyboardEvent>;
        backdropClick: Subject<MouseEvent>;
    };

    function render(): void {
        fixture = TestBed.createComponent(PluginUninstallDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function button(label: string): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        )!;
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        storage = {
            getPluginPurgePreview: vi.fn(() => of(buildPluginPurgePreview())),
            uninstallPlugin: vi.fn(() => of(UNINSTALLED)),
        };
        dialogRef = {
            close: vi.fn(),
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
        const data: PluginUninstallDialogData = { identifier: 'weather', pluginName: 'Weather' };
        TestBed.configureTestingModule({
            imports: [PluginUninstallDialogComponent],
            providers: [
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: DIALOG_DATA, useValue: data },
                { provide: DialogRef, useValue: dialogRef },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('uninstalls only once the preview is loaded, and closes with the plugin uninstalled', () => {
        const preview = new Subject<PluginPurgePreview>();
        storage.getPluginPurgePreview.mockReturnValue(preview);
        render();

        expect(button('Uninstall').disabled).toBe(true);
        button('Uninstall').click();
        expect(storage.uninstallPlugin).not.toHaveBeenCalled();

        preview.next(buildPluginPurgePreview());
        preview.complete();
        fixture.detectChanges();
        button('Uninstall').click();

        expect(storage.uninstallPlugin).toHaveBeenCalledWith('weather');
        expect(dialogRef.close).toHaveBeenCalledWith(UNINSTALLED);
    });

    it('stays open when the uninstall is refused', () => {
        storage.uninstallPlugin.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: {
                            type: 'client_error',
                            errors: [
                                { code: 'plugin_not_uninstallable', detail: 'Refused.', attr: null, context: null },
                            ],
                        },
                    })
            )
        );
        render();
        button('Uninstall').click();
        fixture.detectChanges();

        expect(storage.uninstallPlugin).toHaveBeenCalledWith('weather');
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(element.querySelector('.dialog__error')).not.toBeNull();
    });
});
