import { NO_ERRORS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { SectionHeightService } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../services/notifications';
import { AgentDefinitionsApiService } from '../../../../services/agent-definitions-api.service';
import { AgentLabelsApiService, SurfaceLabelsApiService } from '../../../../services/agent-labels-api.service';
import { AgentsPageStore } from '../../../../services/agents-page-store.service';
import { ExplorerToolsStore } from '../../../../services/explorer-tools-store.service';
import { SurfaceCatalogsStore } from '../../../../services/surface-catalogs-store.service';
import { SurfaceDragService } from '../../../../services/surface-drag.service';
import { SurfacesApiService } from '../../../../services/surfaces-api.service';
import { ExplorerComponent } from './explorer.component';

/** The explorer over the real page store (no agents or surfaces); the sections' own trees stay unrendered. */
function render(): { fixture: ComponentFixture<ExplorerComponent>; store: AgentsPageStore } {
    TestBed.configureTestingModule({
        providers: [
            AgentsPageStore,
            { provide: AgentDefinitionsApiService, useValue: { getAgentDefinitions: () => of([]) } },
            { provide: SurfacesApiService, useValue: { getSurfaces: () => of([]) } },
            { provide: AgentLabelsApiService, useValue: { getLabels: () => of([]) } },
            { provide: SurfaceLabelsApiService, useValue: { getLabels: () => of([]) } },
            { provide: PermissionsService, useValue: { active: signal(null), can: () => true, canAny: () => true } },
            { provide: ToastService, useValue: {} },
            { provide: SurfaceCatalogsStore, useValue: {} },
            { provide: ExplorerToolsStore, useValue: {} },
            { provide: SurfaceDragService, useValue: { isDragging: signal(false) } },
        ],
    });
    TestBed.overrideComponent(ExplorerComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } });
    const store = TestBed.inject(AgentsPageStore);
    store.load();
    const fixture = TestBed.createComponent(ExplorerComponent);
    fixture.autoDetectChanges();
    return { fixture, store };
}

describe('ExplorerComponent', () => {
    beforeEach(() => localStorage.clear());
    afterEach(() => localStorage.clear());

    it('shows its sections in the order the Branches window set', async () => {
        localStorage.setItem('agents-explorer/sectionOrder', JSON.stringify(['tools', 'surfaces']));
        const { fixture, store } = render();

        const shown = () =>
            Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('[data-section-id]')).map(
                (section) => section.dataset['sectionId']
            );
        expect(shown()).toEqual(['agents', 'tools', 'surfaces']);

        store.moveSection('surfaces', 1);
        await fixture.whenStable();
        expect(shown()).toEqual(['agents', 'surfaces', 'tools']);
    });

    // A closed sidebar measures 0 (display: none); clamping then would cut every stored height to the floor.
    it('keeps a section height set by hand while the sidebar is closed', async () => {
        const { fixture, store } = render();
        const key = fixture.componentInstance.sectionHeightKey('agents');
        const heights = TestBed.inject(SectionHeightService);
        store.showSidebar.set(false);
        await fixture.whenStable();

        heights.setHeight(key, 500, 0, Number.POSITIVE_INFINITY);
        await fixture.whenStable();

        expect([fixture.componentInstance.sectionHeight('agents'), heights.getHeight(key)()]).toEqual([500, 500]);
    });
});
