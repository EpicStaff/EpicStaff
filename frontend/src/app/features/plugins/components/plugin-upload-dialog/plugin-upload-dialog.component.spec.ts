import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    pressEscape,
    provideFakeDialogRef,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { PluginUploadEvent } from '../../models/plugin-admin.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { PluginUploadDialogComponent } from './plugin-upload-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PluginUploadDialogComponent', () => {
    afterEach(() => vi.unstubAllGlobals());

    // A stray click must not drop the chosen package; Esc is a deliberate close.
    it('closes with nothing on Esc and stays open on a backdrop click', () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        const dialogRef = createFakeDialogRef();
        TestBed.configureTestingModule({
            imports: [PluginUploadDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideFakeDialogRef(dialogRef),
                {
                    provide: PluginsAdminStorageService,
                    useValue: { uploadPackage: () => new Subject<PluginUploadEvent>() },
                },
            ],
        });
        TestBed.createComponent(PluginUploadDialogComponent).detectChanges();

        clickBackdrop(dialogRef);
        expect(dialogRef.close).not.toHaveBeenCalled();

        pressEscape(dialogRef);
        expect(closeResults(dialogRef.close)).toEqual([undefined]);
    });
});
