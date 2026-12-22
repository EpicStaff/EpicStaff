import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { of, Subject, throwError } from 'rxjs';

import { PluginDetail, PluginGrant } from '../../models/plugin-admin.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import {
    buildGrantPurgePreview,
    buildPluginDetail,
    buildPluginGrant,
    buildPluginPurgePreview,
} from '../../testing/plugin-fixtures';
import {
    PluginPurgeDialogComponent,
    PluginPurgeDialogData,
    PluginPurgeDialogResult,
} from './plugin-purge-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const GRANT = buildPluginGrant();
const DELETING_GRANT: PluginGrant = { ...GRANT, state: 'purging', allowed_actions: [] };
const DELETING_PLUGIN: PluginDetail = buildPluginDetail({ state: 'purging', allowed_actions: [] });

describe('PluginPurgeDialogComponent', () => {
    afterEach(() => vi.unstubAllGlobals());

    it.each<[string, PluginPurgeDialogData, string, unknown[], PluginPurgeDialogResult]>([
        [
            'a grant',
            { scope: 'grant', identifier: 'weather', pluginName: 'Weather', grant: GRANT },
            'purge-weather-Acme',
            ['grant', 'weather', GRANT.id, 'purge-weather-Acme'],
            { scope: 'grant', grant: DELETING_GRANT },
        ],
        [
            'a plugin',
            { scope: 'plugin', identifier: 'weather', pluginName: 'Weather' },
            'purge-weather',
            ['plugin', 'weather', 'purge-weather'],
            { scope: 'plugin', plugin: DELETING_PLUGIN },
        ],
    ])(
        'deletes %s only once the exact phrase is typed, and sends it as typed',
        (_scope, data, phrase, sent, result) => {
            vi.stubGlobal('ResizeObserver', ResizeObserverStub);
            const requests: unknown[][] = [];
            const storage = {
                getGrantPurgePreview: vi.fn(() => of(buildGrantPurgePreview())),
                purgeGrant: vi.fn((...args: unknown[]) => {
                    requests.push(['grant', ...args]);
                    return of(DELETING_GRANT);
                }),
                getPluginPurgePreview: vi.fn(() => of(buildPluginPurgePreview())),
                purgePlugin: vi.fn((...args: unknown[]) => {
                    requests.push(['plugin', ...args]);
                    return of(DELETING_PLUGIN);
                }),
            };
            const dialogRef = {
                close: vi.fn(),
                keydownEvents: new Subject<KeyboardEvent>(),
                backdropClick: new Subject<MouseEvent>(),
            };
            TestBed.configureTestingModule({
                imports: [PluginPurgeDialogComponent],
                providers: [
                    { provide: PluginsAdminStorageService, useValue: storage },
                    { provide: DIALOG_DATA, useValue: data },
                    { provide: DialogRef, useValue: dialogRef },
                ],
            });
            const fixture = TestBed.createComponent(PluginPurgeDialogComponent);
            const element = fixture.nativeElement as HTMLElement;
            fixture.detectChanges();
            const deleteButton = (): HTMLButtonElement =>
                Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
                    (candidate) => candidate.textContent?.trim() === 'Delete permanently'
                )!;
            const type = (typed: string): void => {
                const input = element.querySelector<HTMLInputElement>('.purge__verification-input')!;
                input.value = typed;
                input.dispatchEvent(new Event('input'));
                fixture.detectChanges();
            };

            for (const near of ['', phrase.toUpperCase(), `${phrase} `, ` ${phrase}`]) {
                type(near);
                expect(deleteButton().disabled, JSON.stringify(near)).toBe(true);
                deleteButton().click();
            }
            expect(requests).toEqual([]);

            type(phrase);
            deleteButton().click();

            expect(requests).toEqual([sent]);
            expect(dialogRef.close).toHaveBeenCalledWith(result);
        }
    );

    describe('when the server refuses to delete a grant', () => {
        function renderRefused(code: string, status: number) {
            vi.stubGlobal('ResizeObserver', ResizeObserverStub);
            const storage = {
                getGrantPurgePreview: vi
                    .fn()
                    .mockReturnValueOnce(of(buildGrantPurgePreview()))
                    .mockReturnValue(of(buildGrantPurgePreview({ verification_phrase: 'purge-weather-Acme Corp' }))),
                purgeGrant: vi.fn(() =>
                    throwError(
                        () =>
                            new HttpErrorResponse({
                                status,
                                error: {
                                    type: 'client_error',
                                    errors: [{ code, detail: 'Refused.', attr: null, context: null }],
                                },
                            })
                    )
                ),
                getPluginPurgePreview: vi.fn(() => of(buildPluginPurgePreview())),
                purgePlugin: vi.fn(() => of(DELETING_PLUGIN)),
            };
            const dialogRef = {
                close: vi.fn(),
                keydownEvents: new Subject<KeyboardEvent>(),
                backdropClick: new Subject<MouseEvent>(),
            };
            TestBed.configureTestingModule({
                imports: [PluginPurgeDialogComponent],
                providers: [
                    { provide: PluginsAdminStorageService, useValue: storage },
                    {
                        provide: DIALOG_DATA,
                        useValue: { scope: 'grant', identifier: 'weather', pluginName: 'Weather', grant: GRANT },
                    },
                    { provide: DialogRef, useValue: dialogRef },
                ],
            });
            const fixture = TestBed.createComponent(PluginPurgeDialogComponent);
            const element = fixture.nativeElement as HTMLElement;
            fixture.detectChanges();
            const deleteButton = (): HTMLButtonElement =>
                Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
                    (candidate) => candidate.textContent?.trim() === 'Delete permanently'
                )!;
            const type = (typed: string): void => {
                const input = element.querySelector<HTMLInputElement>('.purge__verification-input')!;
                input.value = typed;
                input.dispatchEvent(new Event('input'));
                fixture.detectChanges();
            };

            type('purge-weather-Acme');
            deleteButton().click();
            fixture.detectChanges();
            return { storage, dialogRef, deleteButton, type };
        }

        it('stays open, loads the preview again for the new phrase, and asks for it anew', () => {
            const { storage, dialogRef, deleteButton, type } = renderRefused('invalid_purge_phrase', 400);

            expect(dialogRef.close).not.toHaveBeenCalled();
            expect(storage.getGrantPurgePreview).toHaveBeenCalledTimes(2);
            expect(deleteButton().disabled).toBe(true);

            type('purge-weather-Acme Corp');
            deleteButton().click();

            expect(storage.purgeGrant).toHaveBeenLastCalledWith('weather', GRANT.id, 'purge-weather-Acme Corp');
        });

        it('stays open on another refusal, without loading the preview again', () => {
            const { storage, dialogRef } = renderRefused('grant_not_purgeable', 409);

            expect(dialogRef.close).not.toHaveBeenCalled();
            expect(storage.getGrantPurgePreview).toHaveBeenCalledTimes(1);
        });
    });
});
