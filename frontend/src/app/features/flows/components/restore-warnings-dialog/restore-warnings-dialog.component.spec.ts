import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { RestoreWarning } from '../../models/graph.model';
import { RestoreWarningsDialogComponent, RestoreWarningsDialogData } from './restore-warnings-dialog.component';

// jsdom has no ResizeObserver; app-button's collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const DELETED_AGENT: RestoreWarning = {
    type: 'fk_nulled',
    node_name: 'Writer',
    node_id: 3,
    reason: 'agent 9 no longer exists',
};

function fileAccessDropped(overrides: Partial<RestoreWarning> = {}): RestoreWarning {
    return {
        type: 'file_access_dropped',
        path: 'reports/q1.csv',
        actions: ['edit'],
        source: 'Fetch data',
        message: "Dropped edit on 'reports/q1.csv' in 'Fetch data' — you do not hold it",
        ...overrides,
    };
}

describe('RestoreWarningsDialogComponent', () => {
    let fixture: ComponentFixture<RestoreWarningsDialogComponent>;
    let close: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        close = vi.fn();
    });

    afterEach(() => vi.unstubAllGlobals());

    function open(warnings: RestoreWarning[]): void {
        const data: RestoreWarningsDialogData = { warnings };
        TestBed.configureTestingModule({
            imports: [RestoreWarningsDialogComponent],
            providers: [
                { provide: DialogRef, useValue: { close } as unknown as DialogRef },
                { provide: DIALOG_DATA, useValue: data },
            ],
        });
        fixture = TestBed.createComponent(RestoreWarningsDialogComponent);
        fixture.detectChanges();
    }

    const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const title = (): string => root().querySelector('.dialog-title')?.textContent?.trim() ?? '';
    const message = (): string => root().querySelector('.dialog-message')?.textContent ?? '';
    const items = (): string[] =>
        Array.from(root().querySelectorAll('.warning-item')).map((item) =>
            (item.textContent ?? '').replace(/\s+/g, ' ').trim()
        );

    it('shows the message of a dropped file action under a header that fits', () => {
        open([fileAccessDropped()]);

        expect(title()).toBe('File Access Reduced');
        expect(message()).not.toContain('deleted');
        expect(items()).toEqual(["Dropped edit on 'reports/q1.csv' in 'Fetch data' — you do not hold it"]);
    });

    it('shows a dropped action on a purged file (no path) by its message', () => {
        open([fileAccessDropped({ path: '', message: "Dropped view on a deleted file in 'Fetch data'" })]);

        expect(items()).toEqual(["Dropped view on a deleted file in 'Fetch data'"]);
    });

    it('keeps the missing-dependencies header and text for the existing warning types', () => {
        open([DELETED_AGENT]);

        expect(title()).toBe('Missing Dependencies');
        expect(items()).toEqual(['In node Writer, agent 9 no longer exists']);
    });

    it('shows both kinds under a header that covers them', () => {
        open([DELETED_AGENT, fileAccessDropped()]);

        expect(title()).toBe('Restore Warnings');
        expect(message()).toContain('dependencies');
        expect(message()).toContain('file access');
        expect(items()).toEqual([
            'In node Writer, agent 9 no longer exists',
            "Dropped edit on 'reports/q1.csv' in 'Fetch data' — you do not hold it",
        ]);
    });

    it('closes with the node id when a warning about a node is clicked; a dropped file action opens nothing', () => {
        open([fileAccessDropped(), DELETED_AGENT]);

        expect(root().querySelectorAll('.warning-item--clickable')).toHaveLength(1);
        root().querySelector<HTMLButtonElement>('.warning-item--clickable')?.click();

        expect(close).toHaveBeenCalledExactlyOnceWith(3);
    });
});
