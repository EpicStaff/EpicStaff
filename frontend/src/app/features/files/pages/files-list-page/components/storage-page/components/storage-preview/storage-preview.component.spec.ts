import { TestBed } from '@angular/core/testing';
import { ActionCode } from '@shared/models';

import { PermissionsService } from '../../../../../../../../services/auth/permissions.service';
import { StorageItem } from '../../../../../../models/storage.models';
import { StorageApiService } from '../../../../../../services/storage-api.service';
import { StoragePreviewComponent } from './storage-preview.component';

// A folder is never downloaded for preview, so the storage API is never called.
const FOLDER: StorageItem = { id: 10, name: 'reports', path: 'reports/', type: 'folder' };

describe('StoragePreviewComponent actions on the shown item', () => {
    /** Shows the item, opens ⋮ and returns the menu entries, or null when there is no ⋮. Files are granted at type level. */
    function menuOf(item: StorageItem): string[] | null {
        TestBed.configureTestingModule({
            imports: [StoragePreviewComponent],
            providers: [
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
                { provide: StorageApiService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(StoragePreviewComponent);
        fixture.componentRef.setInput('item', item);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;
        const kebab = host.querySelector<HTMLButtonElement>('.storage-preview__kebab');
        if (!kebab) return null;
        kebab.click();
        fixture.detectChanges();
        return Array.from(host.querySelectorAll('.storage-preview__context-menu-item')).map(
            (entry) => entry.textContent?.trim() ?? ''
        );
    }

    it.each([
        {
            case: 'without Edit hides Rename',
            actions: [ActionCode.Read, ActionCode.Export, ActionCode.Delete],
            menu: ['Download', 'Copy to...', 'View details', 'Delete'],
        },
        {
            case: 'with Edit shows Rename',
            actions: [ActionCode.Read, ActionCode.Update],
            menu: ['Copy to...', 'Rename', 'View details'],
        },
    ])('an item $case, whatever the role grants for every file', ({ actions, menu }) => {
        expect(menuOf({ ...FOLDER, entity_actions_allowed: actions })).toEqual(menu);
    });

    it.each([
        { case: 'passed through', folder: { ...FOLDER, limited: true, entity_actions_allowed: [] } },
        { case: 'a drop box', folder: { ...FOLDER, upload_only: true, entity_actions_allowed: [ActionCode.Create] } },
    ])('offers no menu on a folder seen by name only ($case)', ({ folder }) => {
        expect(menuOf(folder)).toBeNull();
    });
});

// Open, the storage tree's header holds the sidebar toggle; closed, the preview's header does.
describe('StoragePreviewComponent sidebar toggle', () => {
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    it.each([
        [true, []],
        [false, ['Show sidebar']],
    ])('with the sidebar open: %s, shows %j', (showSidebar, toggles) => {
        TestBed.configureTestingModule({
            imports: [StoragePreviewComponent],
            providers: [
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
                { provide: StorageApiService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(StoragePreviewComponent);
        fixture.componentRef.setInput('item', FOLDER);
        fixture.componentRef.setInput('showSidebar', showSidebar);
        fixture.detectChanges();

        const shown = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll('app-sidebar-toggle-button button')
        ).map((button) => button.getAttribute('aria-label'));
        expect(shown).toEqual(toggles);
    });
});
