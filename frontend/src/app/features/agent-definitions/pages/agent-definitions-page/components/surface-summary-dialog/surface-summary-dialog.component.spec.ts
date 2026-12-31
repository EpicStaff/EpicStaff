import { DIALOG_DATA } from '@angular/cdk/dialog';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { EMPTY } from 'rxjs';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { provideFakeDialogRef } from '../../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CollectionsStorageService } from '../../../../../knowledge-sources/services/collections-storage.service';
import { CombinedSurface } from '../../../../models/surface.model';
import { SurfaceCatalogsStore } from '../../../../services/surface-catalogs-store.service';
import { SurfaceSummaryDialogComponent, SurfaceSummaryDialogData } from './surface-summary-dialog.component';

// jsdom has no ResizeObserver; the card's overflow tooltips need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('SurfaceSummaryDialogComponent files', () => {
    it("tells which combined file is affected by access the reader can't see, and names nothing hidden", async () => {
        const storageItems = [
            {
                storage_file: 7,
                can_list: 'unset',
                can_view: 'allow',
                can_edit: 'unset',
                can_delete: 'unset',
                affected_by_hidden: true,
            },
            {
                storage_file: 8,
                can_list: 'unset',
                can_view: 'allow',
                can_edit: 'unset',
                can_delete: 'unset',
                affected_by_hidden: false,
            },
        ] as const;
        const combined: CombinedSurface = {
            instructions: '',
            python_tools: [],
            mcp_tools: [],
            storage_items: [...storageItems],
            knowledge: [],
        };
        const data: SurfaceSummaryDialogData = {
            combined,
            placeLabel: 'Chat',
            hideInstructions: true,
            hideDescriptions: true,
        };
        TestBed.configureTestingModule({
            providers: [
                provideFakeDialogRef(),
                { provide: DIALOG_DATA, useValue: data },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, loadCatalog: () => EMPTY },
                },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ConfigService, useValue: { isRealtimeEnabled: false } },
            ],
        });
        TestBed.overrideComponent(SurfaceSummaryDialogComponent, {
            set: {
                providers: [
                    {
                        provide: SurfaceCatalogsStore,
                        useValue: {
                            pythonTools: signal([]),
                            mcpTools: signal([]),
                            pythonToolsLoaded: signal(false),
                            mcpToolsLoaded: signal(false),
                            collectionsLoaded: signal(false),
                            collections: signal([]),
                            storageTree: signal([
                                { id: 7, name: 'report.pdf', path: 'report.pdf', type: 'file', children: null },
                                { id: 8, name: 'notes.txt', path: 'notes.txt', type: 'file', children: null },
                            ]),
                            storageFileMeta: signal(new Map()),
                            loadPythonTools: () => EMPTY,
                            loadMcpTools: () => EMPTY,
                            loadCollections: () => EMPTY,
                            loadStorageTree: () => EMPTY,
                        },
                    },
                ],
            },
        });
        const fixture = TestBed.createComponent(SurfaceSummaryDialogComponent);
        fixture.detectChanges();
        await fixture.whenStable();
        const host = fixture.nativeElement as HTMLElement;
        Array.from(host.querySelectorAll<HTMLButtonElement>('.tabs__tab'))
            .find((tab) => tab.textContent?.includes('Files'))
            ?.click();
        fixture.detectChanges();

        const rowText = (name: string): string =>
            Array.from(host.querySelectorAll<HTMLElement>('.file-row')).find((row) => row.textContent?.includes(name))
                ?.textContent ?? '';
        expect(rowText('report.pdf')).toContain("can't see");
        expect(rowText('notes.txt')).not.toBe('');
        expect(rowText('notes.txt')).not.toContain("can't see");
    });
});
