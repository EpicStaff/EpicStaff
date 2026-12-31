import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { ActionCode } from '@shared/models';
import { EMPTY } from 'rxjs';

import { TransferExportService } from '../../../../../../core/services/transfer-export.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { FilesSearchService } from '../../../../../files/services/files-search.service';
import { GetCollectionRequest } from '../../../../models/collection.model';
import { CollectionsStorageService } from '../../../../services/collections-storage.service';
import { CollectionComponent } from './collection/collection.component';
import { CollectionsListItemSidebarComponent } from './collections-list-sidebar.component';

function collection(id: number, actions: ActionCode[] | undefined): GetCollectionRequest {
    return {
        collection_id: id,
        collection_name: `Collection ${id}`,
        rag_configurations: [],
        entity_actions_allowed: actions,
    } as Partial<GetCollectionRequest> as GetCollectionRequest;
}

// jsdom has no ResizeObserver; the overflow tooltip directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

let fixture: ComponentFixture<CollectionsListItemSidebarComponent>;
let exportCollections: ReturnType<typeof vi.fn>;

/** The sidebar with both collections picked for a bulk export; the role grants everything. */
function renderWithBothPicked(secondActions: ActionCode[] | undefined): HTMLButtonElement {
    exportCollections = vi.fn(() => EMPTY);
    TestBed.configureTestingModule({
        providers: [
            { provide: PermissionsService, useValue: { can: () => true } },
            { provide: FilesSearchService, useValue: { searchTerm: signal('') } },
            {
                provide: CollectionsStorageService,
                useValue: { selectedCollectionId: signal(null), setSelectedCollectionId: vi.fn() },
            },
            {
                provide: TransferExportService,
                useValue: { exportingCollectionIds: signal(new Set()), exportCollections },
            },
        ],
    });
    // The cards bring their own services; picking them is done through the sidebar, as their checkbox does.
    TestBed.overrideComponent(CollectionsListItemSidebarComponent, {
        remove: { imports: [CollectionComponent] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    fixture = TestBed.createComponent(CollectionsListItemSidebarComponent);
    fixture.componentRef.setInput('collections', [
        collection(1, [ActionCode.Read, ActionCode.Export]),
        collection(2, secondActions),
    ]);
    fixture.detectChanges();
    const sidebar = fixture.componentInstance;
    sidebar.enterSelectMode();
    sidebar.setChecked(1, true);
    sidebar.setChecked(2, true);
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
        'button[aria-label="Export selected"]'
    )!;
}

describe('CollectionsListItemSidebarComponent bulk export of collections with their own actions', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each([
        { case: 'every picked collection allows Export', second: [ActionCode.Read, ActionCode.Export], exports: true },
        { case: 'a picked collection without its own actions (the role decides)', second: undefined, exports: true },
        { case: 'a picked collection the user may only view', second: [ActionCode.Read], exports: false },
    ])('$case: exports = $exports', ({ second, exports }) => {
        const confirm = renderWithBothPicked(second);

        confirm.click();

        expect(exportCollections).toHaveBeenCalledTimes(exports ? 1 : 0);
        if (!exports) {
            expect(confirm.getAttribute('aria-disabled')).toBe('true');
            const tooltip = fixture.debugElement
                .query((element) => element.nativeElement === confirm)
                .injector.get(MatTooltip);
            expect(tooltip.message).toBe("You can't export 1 of the selected items");
        }
    });
});
