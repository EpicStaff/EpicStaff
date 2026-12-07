import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { of } from 'rxjs';

import { AUDIT_FIELD_CATALOG, AuditFieldCatalog } from '../../models/audit-domain.models';
import { AuditFilterState, DEFAULT_MATCH_SCOPE, EMPTY_AUDIT_FILTER } from '../../models/audit-filter.models';
import { SESSION_FIELD_CATALOG } from '../../models/audit-filter-options';
import { USER_ACTION_FIELD_CATALOG } from '../../models/audit-user-action-filter-options';
import { AuditPresetsStorageService } from '../../services/audit-presets-storage.service';
import { compileAuditFilter } from '../../utils/compile-audit-filter.util';
import { AuditFiltersPanelComponent, AuditFilterTab } from './audit-filters-panel.component';

const matchScope = { ...DEFAULT_MATCH_SCOPE, children: true };

// The template is never rendered: these tests drive the tab switch through the class only.
function setup(
    filter: AuditFilterState,
    tab: AuditFilterTab,
    dialogResult: ConfirmationResult = 'close',
    catalog: AuditFieldCatalog = SESSION_FIELD_CATALOG
) {
    const confirm = vi.fn(() => of(dialogResult));
    TestBed.configureTestingModule({
        providers: [
            { provide: ConfirmationDialogService, useValue: { confirm } },
            { provide: AUDIT_FIELD_CATALOG, useValue: catalog },
        ],
    });
    TestBed.overrideComponent(AuditFiltersPanelComponent, {
        set: { providers: [{ provide: AuditPresetsStorageService, useValue: {} }] },
    });
    const panel = TestBed.createComponent(AuditFiltersPanelComponent).componentInstance;
    panel.filter.set(filter);
    panel.activeTab.set(tab);
    return { panel, confirm };
}

// The filter controls measure themselves with ResizeObserver, which jsdom lacks.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('AuditFiltersPanelComponent tab sync', () => {
    it('writes the Builder filters into the query, but never the search text', () => {
        const { panel } = setup(
            { ...EMPTY_AUDIT_FILTER, searchText: 'needle', statuses: ['failed'], query: 'stale' },
            'builder'
        );

        panel.setActiveTab('query');

        expect(panel.filter()).toMatchObject({ mode: 'query', query: 'status in ("failed")', searchText: 'needle' });
        expect(panel.activeTab()).toBe('query');
    });

    it('leaves an empty query when the Builder has only search text', () => {
        const { panel } = setup({ ...EMPTY_AUDIT_FILTER, searchText: 'needle', query: 'stale' }, 'builder');

        panel.setActiveTab('query');

        expect(panel.filter().query).toBe('');
    });

    it('fills the Builder from a query it can show, without asking', () => {
        const { panel, confirm } = setup(
            { ...EMPTY_AUDIT_FILTER, mode: 'query', query: 'STATUS = failed', searchText: 'needle' },
            'query'
        );

        panel.setActiveTab('builder');

        expect(confirm).not.toHaveBeenCalled();
        expect(panel.filter()).toMatchObject({ mode: 'builder', statuses: ['failed'], searchText: 'needle' });
        expect(panel.activeTab()).toBe('builder');
    });

    it('writes the user action Builder filters into the query', () => {
        const { panel } = setup(
            { ...EMPTY_AUDIT_FILTER, selections: { action: { op: 'in', values: ['created'] } } },
            'builder',
            'close',
            USER_ACTION_FIELD_CATALOG
        );

        panel.setActiveTab('query');

        expect(panel.filter().query).toBe('action in ("created")');
    });

    describe('a query too complex for the Builder', () => {
        const complex: AuditFilterState = {
            ...EMPTY_AUDIT_FILTER,
            mode: 'query',
            query: 'status = failed or kind = event',
            searchText: 'needle',
            matchScope,
        };

        it('keeps the query and the tab on "Keep editing in Query Code"', () => {
            const { panel, confirm } = setup(complex, 'query', false);

            panel.setActiveTab('builder');

            expect(confirm).toHaveBeenCalledOnce();
            expect(panel.filter()).toEqual(complex);
            expect(panel.activeTab()).toBe('query');
        });

        it('clears the query and the Builder, keeping scope and search text, on "Clear and start in Builder"', () => {
            const { panel } = setup({ ...complex, statuses: ['completed'] }, 'query', true);

            panel.setActiveTab('builder');

            expect(panel.filter()).toEqual({ ...EMPTY_AUDIT_FILTER, searchText: 'needle', matchScope });
            expect(panel.activeTab()).toBe('builder');
        });
    });
});

describe('AuditFiltersPanelComponent ID filter for user actions', () => {
    it('filters by the typed record numbers, and by none once cleared', () => {
        TestBed.configureTestingModule({
            providers: [{ provide: AUDIT_FIELD_CATALOG, useValue: USER_ACTION_FIELD_CATALOG }],
        });
        TestBed.overrideComponent(AuditFiltersPanelComponent, {
            set: {
                providers: [
                    {
                        provide: AuditPresetsStorageService,
                        useValue: { load: () => undefined, presetsInScope: () => [] },
                    },
                ],
            },
        });
        const fixture = TestBed.createComponent(AuditFiltersPanelComponent);
        fixture.componentRef.setInput('lookupOptions', {});
        fixture.componentInstance.activeTab.set('builder');
        fixture.detectChanges();
        const root: HTMLElement = fixture.nativeElement;
        const idGroup = Array.from(root.querySelectorAll<HTMLElement>('app-audit-filter-group')).find(
            (item) => item.querySelector('.filter-group__title')?.textContent?.trim() === 'ID'
        )!;

        // the ID filter opens on "specific", a list of numbers
        const input = idGroup.querySelector<HTMLInputElement>('app-audit-id-filter input')!;
        input.value = '4, 7';
        input.dispatchEvent(new Event('change'));
        fixture.detectChanges();

        expect(compileAuditFilter(fixture.componentInstance.filter(), USER_ACTION_FIELD_CATALOG).filters).toEqual({
            field: 'number',
            op: 'in',
            value: [4, 7],
        });

        idGroup.querySelector<HTMLButtonElement>('.filter-group__clear')!.click();
        fixture.detectChanges();

        expect(compileAuditFilter(fixture.componentInstance.filter(), USER_ACTION_FIELD_CATALOG)).toEqual({});
    });
});
