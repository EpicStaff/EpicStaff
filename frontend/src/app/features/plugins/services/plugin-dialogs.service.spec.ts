import { Dialog, DialogConfig, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { DebugElement, getDebugNode } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { of, Subject } from 'rxjs';

import { PackageReview, PluginUploadEvent } from '../models/plugin-admin.model';
import { PluginDialogsService } from './plugin-dialogs.service';
import { PluginsAdminStorageService } from './plugins-admin-storage.service';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PluginDialogsService', () => {
    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        TestBed.inject(OverlayContainer).getContainerElement().innerHTML = '';
        vi.unstubAllGlobals();
    });

    // Through the real CDK dialog: an opener's disableClose would leave Esc doing nothing here.
    it('closes the upload dialog on Esc with nothing, ending an upload under way', () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        const upload = new Subject<PluginUploadEvent>();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: PluginsAdminStorageService, useValue: { uploadPackage: () => upload } },
            ],
        });
        const closedWith: (PackageReview | undefined)[] = [];
        TestBed.inject(PluginDialogsService)
            .openUpload()
            .subscribe((review) => closedWith.push(review));
        TestBed.tick();
        const pane = TestBed.inject(OverlayContainer).getContainerElement();
        const file = new File(['package'], 'weather.esplugin');
        (getDebugNode(pane.querySelector('app-file-uploader')) as DebugElement).triggerEventHandler('filesUploaded', {
            length: 1,
            item: () => file,
        });
        TestBed.tick();
        Array.from(pane.querySelectorAll<HTMLButtonElement>('footer button'))
            .find((button) => button.textContent?.trim() === 'Upload')!
            .click();
        TestBed.tick();
        expect(upload.observed).toBe(true);

        // CDK tells Esc by its key code.
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
        TestBed.tick();

        expect(closedWith).toEqual([undefined]);
        expect(upload.observed).toBe(false);
    });

    it('opens the review dialog without disableClose, so Esc goes through its shell', () => {
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);

        TestBed.inject(PluginDialogsService).openReview({ packageId: 12 }).subscribe();

        expect((open.mock.calls[0][1] as DialogConfig).disableClose).not.toBe(true);
    });
});
