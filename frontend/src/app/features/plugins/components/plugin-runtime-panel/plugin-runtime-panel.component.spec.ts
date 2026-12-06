import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { Observable, of } from 'rxjs';
import type { Mock } from 'vitest';

import { ToastService } from '../../../../services/notifications';
import { PluginBackupList, PluginRestore, PluginUpgrade } from '../../models/plugin-admin.model';
import { PluginRuntimeResponse } from '../../models/plugin-backend.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import {
    buildFailedMigrationUpgrade,
    buildPluginBackup,
    buildPluginBackupList,
    buildPluginPlacement,
    buildPluginRestore,
    buildPluginRuntime,
    buildPluginRuntimeDatabase,
} from '../../testing/plugin-fixtures';
import { PluginRestoreDialogData } from '../plugin-restore-dialog/plugin-restore-dialog.component';
import { PLUGIN_RUNTIME_POLL_MS, PluginRuntimePanelComponent } from './plugin-runtime-panel.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PluginRuntimePanelComponent', () => {
    let fixture: ComponentFixture<PluginRuntimePanelComponent>;
    let element: HTMLElement;
    let storage: {
        getRuntime: Mock<(identifier: string) => Observable<PluginRuntimeResponse>>;
        restart: Mock<(identifier: string) => Observable<PluginRuntimeResponse>>;
        listBackups: Mock<(identifier: string) => Observable<PluginBackupList>>;
    };
    let openRestore: Mock<(data: PluginRestoreDialogData) => Observable<PluginRestore | undefined>>;
    let confirm: Mock<() => Observable<boolean | 'close'>>;
    let changes: number;

    function render(): void {
        fixture = TestBed.createComponent(PluginRuntimePanelComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        fixture.componentRef.setInput('pluginName', 'Weather');
        fixture.componentInstance.runtimeChanged.subscribe(() => changes++);
        fixture.detectChanges();
        TestBed.tick();
        vi.advanceTimersByTime(0);
        fixture.detectChanges();
    }

    function poll(): void {
        vi.advanceTimersByTime(PLUGIN_RUNTIME_POLL_MS);
        fixture.detectChanges();
    }

    function restartButton(): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === 'Restart'
        )!;
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        changes = 0;
        storage = {
            getRuntime: vi.fn(() => of(buildPluginRuntime())),
            restart: vi.fn(() =>
                of(buildPluginRuntime({ placement: buildPluginPlacement({ observed_state: 'starting' }) }))
            ),
            listBackups: vi.fn(() => of(buildPluginBackupList())),
        };
        openRestore = vi.fn(() => of<PluginRestore | undefined>(undefined));
        confirm = vi.fn(() => of<boolean | 'close'>(true));
        TestBed.configureTestingModule({
            imports: [PluginRuntimePanelComponent],
            providers: [
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: PluginDialogsService, useValue: { openRestore } },
            ],
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('polls while shown and stops when destroyed', () => {
        render();
        expect(storage.getRuntime).toHaveBeenCalledTimes(1);

        poll();
        poll();
        expect(storage.getRuntime).toHaveBeenCalledTimes(3);

        fixture.destroy();
        vi.advanceTimersByTime(PLUGIN_RUNTIME_POLL_MS * 3);
        expect(storage.getRuntime).toHaveBeenCalledTimes(3);
    });

    it('skips the polls while the browser tab is hidden', () => {
        let hidden = true;
        const hiddenProperty = vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
        try {
            render();
            poll();
            expect(storage.getRuntime).not.toHaveBeenCalled();

            hidden = false;
            poll();
            expect(storage.getRuntime).toHaveBeenCalledTimes(1);
        } finally {
            hiddenProperty.mockRestore();
        }
    });

    it('tells when the process moved between polls, so the plugin state can be reloaded', () => {
        render();
        poll();
        expect(changes).toBe(0);

        storage.getRuntime.mockReturnValue(
            of(buildPluginRuntime({ placement: buildPluginPlacement({ observed_state: 'failed' }) }))
        );
        poll();

        expect(changes).toBe(1);
    });

    it('restarts only after confirmation, and tells the page once', () => {
        render();

        confirm.mockReturnValueOnce(of(false));
        restartButton().click();
        expect(storage.restart).not.toHaveBeenCalled();

        restartButton().click();
        fixture.detectChanges();

        expect(storage.restart).toHaveBeenCalledWith('weather');
        // Once, although the answer also moved the process from running to starting.
        expect(changes).toBe(1);
    });

    describe('during an upgrade', () => {
        /** The backups of Weather's failed upgrade to 0.7.1: its own, and one of the upgrade to 0.7.0 before it. */
        const BACKUPS = buildPluginBackupList({
            backups: [
                buildPluginBackup({
                    id: 62,
                    file_name: '20261021T110100Z-u8-pre_upgrade.dump',
                    version: '0.7.0',
                    upgrade: { id: 8, to_version: '0.7.1' },
                    created_at: '2026-10-21T11:01:00Z',
                    restorable: true,
                    not_restorable_reason: null,
                }),
                buildPluginBackup({ not_restorable_reason: 'earlier_upgrade' }),
            ],
        });

        function restoreButtons(): NodeListOf<HTMLButtonElement> {
            return element.querySelectorAll<HTMLButtonElement>('.backups__row button');
        }

        function showUpgrade(upgrade: PluginUpgrade | null): void {
            fixture.componentRef.setInput('openUpgrade', upgrade);
            fixture.detectChanges();
            TestBed.tick();
            fixture.detectChanges();
        }

        beforeEach(() => {
            storage.getRuntime.mockReturnValue(
                of(
                    buildPluginRuntime({
                        database: buildPluginRuntimeDatabase(),
                        upgrade: { from_version: '0.7.0', to_version: '0.7.1' },
                    })
                )
            );
            storage.listBackups.mockReturnValue(of(BACKUPS));
        });

        it('offers Restore… only on a backup the server allows, opens the restore dialog with its phrase, and reloads once it is asked for', () => {
            openRestore.mockReturnValue(of(buildPluginRestore({ state: 'pending', step: null })));
            render();

            expect(restoreButtons()).toHaveLength(1);
            restoreButtons()[0].click();
            fixture.detectChanges();

            expect(openRestore).toHaveBeenCalledWith({
                identifier: 'weather',
                pluginName: 'Weather',
                databaseName: 'plugin_weather',
                backup: BACKUPS.backups[0],
                verificationPhrase: 'restore-weather',
            });
            expect(changes).toBe(1);
            expect(storage.listBackups).toHaveBeenCalledTimes(2);
        });

        it('loads the backups again on every runtime poll, and at once when the open upgrade moves', () => {
            render();
            expect(storage.listBackups).toHaveBeenCalledTimes(1);

            // A cancel closes the upgrade without the page's poll seeing it first: the runtime poll catches it.
            storage.listBackups.mockReturnValue(
                of(
                    buildPluginBackupList({
                        backups: BACKUPS.backups.map((backup) => ({
                            ...backup,
                            restorable: false,
                            not_restorable_reason: 'earlier_upgrade' as const,
                        })),
                    })
                )
            );
            poll();
            expect(storage.listBackups).toHaveBeenCalledTimes(2);
            expect(restoreButtons()).toHaveLength(0);

            showUpgrade(buildFailedMigrationUpgrade());
            expect(storage.listBackups).toHaveBeenCalledTimes(3);

            showUpgrade(buildFailedMigrationUpgrade({ restore: buildPluginRestore() }));
            expect(storage.listBackups).toHaveBeenCalledTimes(4);

            showUpgrade(buildFailedMigrationUpgrade({ restore: buildPluginRestore() }));
            expect(storage.listBackups).toHaveBeenCalledTimes(4);
        });
    });
});
