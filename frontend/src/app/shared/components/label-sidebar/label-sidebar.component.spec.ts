// Pins the read-only label sidebar: it lists labels, but offers no way to add, rename, delete or assign one (labels are
// assigned by dragging a label row onto a card).
// Component layer: the sidebar over the flows label store, the backend played by HttpTestingController.
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { LabelColor, LabelDto } from '@shared/models';
import { LABELS_STORE } from '@shared/services';

import { LabelsStorageService } from '../../../features/flows/services/labels-storage.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { LabelSidebarComponent } from './label-sidebar.component';

const LABELS_URL = '/api/labels/';

function label(id: number, name: string): LabelDto {
    return {
        id,
        name,
        parent: null,
        full_path: name,
        created_at: '2026-01-01T00:00:00Z',
        metadata: { color: LabelColor.Default },
    };
}

const LABELS = [label(1, 'Getting started'), label(2, 'Support')];

// jsdom has no ResizeObserver; the overflow directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('LabelSidebarComponent read-only', () => {
    let fixture: ComponentFixture<LabelSidebarComponent>;
    let http: HttpTestingController;

    /** The sidebar over two labels, for a user who may create, rename and delete labels. */
    function render(inputs: { readonly?: boolean }): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: LABELS_STORE, useExisting: LabelsStorageService },
            ],
        });
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: null,
            permissions: '*',
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(LabelSidebarComponent);
        fixture.componentRef.setInput('storageKey', 'label-sidebar-spec');
        for (const [name, value] of Object.entries(inputs)) {
            fixture.componentRef.setInput(name, value);
        }
        fixture.detectChanges();
        http.expectOne({ method: 'GET', url: LABELS_URL }).flush({
            count: LABELS.length,
            next: null,
            previous: null,
            results: LABELS,
        });
        fixture.detectChanges();
    }

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const labelRows = (): HTMLElement[] =>
        Array.from(host().querySelectorAll<HTMLElement>('[data-test="label-sidebar-item"]'));
    /** Every control that adds, renames or deletes a label. */
    const editingControls = (): Element[] =>
        Array.from(host().querySelectorAll('[data-test="label-sidebar-add-button"], .item-actions button'));

    it.each([
        { case: 'an editable sidebar offers label editing and dragging', inputs: {}, editable: true },
        { case: 'a read-only sidebar offers neither', inputs: { readonly: true }, editable: false },
    ])('$case', ({ inputs, editable }) => {
        render(inputs);

        expect(labelRows().map((row) => row.querySelector('.label-name')?.textContent?.trim())).toEqual([
            'Getting started',
            'Support',
        ]);
        expect(editingControls().length > 0).toBe(editable);
        // A label is assigned by dragging its row onto a card.
        expect(labelRows().map((row) => row.getAttribute('draggable') === 'true')).toEqual([editable, editable]);
    });
});
