import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { EMPTY } from 'rxjs';

import { LabelsStorageService } from '../../../features/flows/services/labels-storage.service';
import { ToolsLabelsStorageService } from '../../../features/tools/services/tools-labels-storage.service';
import { page, TOOL_LABELS } from '../../../features/tools/utils/builtin-tool-labels.testing';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { LabelColor, LabelDto, ResourceCode } from '../../models';
import { LABELS_STORE } from '../../services/labels-store.token';
import { ConfirmationDialogService } from '../cofirm-dialog/confimation-dialog.service';
import { LabelSidebarComponent } from './label-sidebar.component';

// The page slides the sidebar out (SidebarSlideComponent); `open` only tells the header toggle which way it goes.
describe('LabelSidebarComponent open input', () => {
    it.each([
        [true, 'true'],
        [false, 'false'],
    ])('open: %s, its toggle aria-expanded %s', (open, ariaExpanded) => {
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: LABELS_STORE,
                    useValue: {
                        labelTree: signal([]),
                        activeLabelFilter: signal('all'),
                        loadLabels: () => EMPTY,
                        setActiveLabelFilter: () => undefined,
                    },
                },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
            ],
        });
        const fixture = TestBed.createComponent(LabelSidebarComponent);
        fixture.componentRef.setInput('storageKey', 'flows');
        fixture.componentRef.setInput('open', open);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;

        expect(
            host.querySelector('.sidebar-header app-sidebar-toggle-button button')!.getAttribute('aria-expanded')
        ).toBe(ariaExpanded);
    });
});

describe('LabelSidebarComponent on the Tools page with built-in labels', () => {
    it('lists built-in labels first, locked with "Built-in label" and without actions; org labels keep theirs', () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: LABELS_STORE, useExisting: ToolsLabelsStorageService },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
            ],
        });
        const backend = TestBed.inject(HttpTestingController);
        TestBed.inject(ToolsLabelsStorageService).loadLabels().subscribe();
        backend.match('/api/tool-labels/').forEach((request) => request.flush(page(TOOL_LABELS)));
        const fixture = TestBed.createComponent(LabelSidebarComponent);
        fixture.componentRef.setInput('storageKey', 'tools');
        fixture.componentRef.setInput('resourceCode', ResourceCode.Tools);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;
        const buttonNamed = (name: string) =>
            Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(
                (button) => button.getAttribute('aria-label') === name
            );
        buttonNamed('Expand Storage')?.click();
        fixture.detectChanges();

        /** The label a row element belongs to: the nearest ancestor holding a label's select button. */
        const rowNameOf = (element: HTMLElement): string | undefined => {
            for (let current: HTMLElement | null = element; current; current = current.parentElement) {
                const select = current.querySelector('button[aria-pressed]');
                if (select) return visibleName(select);
            }
            return undefined;
        };
        /** The name a label's select button shows, without its screen-reader-only text. */
        const visibleName = (button: Element) =>
            Array.from(button.childNodes)
                .filter((node) => node.nodeType === Node.TEXT_NODE)
                .map((node) => node.textContent)
                .join('')
                .trim();
        const labelButtons = Array.from(host.querySelectorAll('button[aria-pressed]')).filter((button) =>
            TOOL_LABELS.some((label) => label.name === visibleName(button))
        );
        const labelNames = labelButtons.map(visibleName);
        const announcedBuiltIn = labelButtons
            .filter((button) => button.textContent?.includes(', built-in label'))
            .map(visibleName);
        const locked = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .filter((element) => element.injector.get(MatTooltip).message === 'Built-in label')
            .map((element) => rowNameOf(element.nativeElement as HTMLElement));
        const actionsOf = (name: string) =>
            [`Add sublabel to ${name}`, `Rename ${name}`, `Delete ${name}`].filter((action) => buttonNamed(action));

        expect(labelNames).toEqual(['Storage', 'Read', 'Write', 'Web', 'Alpha', 'Zeta']);
        expect(locked).toEqual(['Storage', 'Read', 'Write', 'Web']);
        expect(announcedBuiltIn).toEqual(['Storage', 'Read', 'Write', 'Web']);
        expect(['Storage', 'Read', 'Write', 'Web'].flatMap(actionsOf)).toEqual([]);
        expect(actionsOf('Alpha')).toEqual(['Add sublabel to Alpha', 'Rename Alpha', 'Delete Alpha']);
    });
});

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

// Read-only, it lists labels but offers no way to add, rename, delete or assign one (labels are assigned by dragging a
// label row onto a card).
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
