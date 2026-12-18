import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { LABELS_STORE } from '@shared/services';

import { ConfigService } from '../../../../../../services/config';
import { ToolsLabelsStorageService } from '../../../../services/tools-labels-storage.service';
import { ALPHA, page, TOOL_LABELS } from '../../../../utils/builtin-tool-labels.testing';
import { ToolsBulkActionsMenuComponent } from './tools-bulk-actions-menu.component';

// jsdom has no ResizeObserver; the dropdown's footer buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('ToolsBulkActionsMenuComponent Manage labels', () => {
    it("offers only the organization's labels, never a built-in one", () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: LABELS_STORE, useExisting: ToolsLabelsStorageService },
            ],
        });
        const backend = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(ToolsBulkActionsMenuComponent);
        fixture.componentRef.setInput('showManageLabels', true);
        fixture.componentRef.setInput('commonLabelIds', [ALPHA]);
        fixture.detectChanges();
        backend.match('/api/tool-labels/').forEach((request) => request.flush(page(TOOL_LABELS)));

        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('[role="menuitem"]'))
            .find((item) => item.textContent?.trim() === 'Manage labels')!
            .click();
        fixture.detectChanges();
        const offered = Array.from(
            TestBed.inject(OverlayContainer).getContainerElement().querySelectorAll('input[type="checkbox"]')
        ).map((box) => box.getAttribute('aria-label'));

        expect(offered).toEqual(['Alpha', 'Zeta']);
    });
});
