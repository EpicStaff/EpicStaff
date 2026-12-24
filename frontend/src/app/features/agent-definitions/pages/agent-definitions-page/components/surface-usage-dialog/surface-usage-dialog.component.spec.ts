import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import {
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { SurfaceUsage } from '../../../../models/surface-usage.model';
import { SurfaceUsageDialogComponent, SurfaceUsageDialogData } from './surface-usage-dialog.component';

/** jsdom has no ResizeObserver, which the overflow tooltip on the shell title needs. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const USAGE: SurfaceUsage = {
    agents: [{ agentId: 42, agentName: 'Support bot', placeLabel: 'Chat' }],
    flows: [],
    hiddenAgentCount: 0,
    hiddenFlowCount: 0,
};

describe('SurfaceUsageDialogComponent', () => {
    let dialogRef: FakeDialogRef;
    let fixture: ComponentFixture<SurfaceUsageDialogComponent>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        // The resource the opener loads the usage with, already loaded.
        const usage = { hasValue: () => true, value: () => USAGE, error: () => undefined, reload: vi.fn() };
        TestBed.configureTestingModule({
            imports: [SurfaceUsageDialogComponent],
            providers: [
                // The shell icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { usage } as unknown as SurfaceUsageDialogData },
            ],
        });
        fixture = TestBed.createComponent(SurfaceUsageDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function shell(): HTMLElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('app-dialog-shell')!;
    }

    // The opener selects the agent it is closed with.
    it('closes with the agent id when an agent is opened', () => {
        shell().querySelector<HTMLButtonElement>('button[aria-label="Open Support bot"]')!.click();

        expect(dialogRef.close.mock.calls).toEqual([[42]]);
    });
});
