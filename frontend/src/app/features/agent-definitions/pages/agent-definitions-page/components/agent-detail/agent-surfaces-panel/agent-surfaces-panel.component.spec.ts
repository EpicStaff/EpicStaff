import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { AgentSurfacesPanelComponent } from './agent-surfaces-panel.component';
import { SurfaceCardComponent } from './surface-card/surface-card.component';

function categoryButtons(readOnly: boolean): { addFromShared: number; createSurface: number } {
    // The role allows everything: only the agent's own answer, `readOnly`, can hide the buttons.
    TestBed.configureTestingModule({
        providers: [{ provide: PermissionsService, useValue: { can: () => true } }],
    });
    TestBed.overrideComponent(AgentSurfacesPanelComponent, {
        remove: { imports: [SurfaceCardComponent] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(AgentSurfacesPanelComponent);
    fixture.componentRef.setInput('agentId', 3);
    fixture.componentRef.setInput('readOnly', readOnly);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    return {
        addFromShared: host.querySelectorAll('[aria-label="Add from shared"]').length,
        createSurface: host.querySelectorAll('[aria-label="Create surface"]').length,
    };
}

// jsdom has no ResizeObserver; the buttons that collapse to their icon need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AgentSurfacesPanelComponent on an agent the user may not edit', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('offers Add from shared and Create surface on an agent the user may edit', () => {
        const buttons = categoryButtons(false);
        expect(buttons.addFromShared).toBeGreaterThan(0);
        expect(buttons.createSurface).toBe(buttons.addFromShared);
    });

    it('offers neither on an agent the user may not edit, whatever the role allows', () => {
        expect(categoryButtons(true)).toEqual({ addFromShared: 0, createSurface: 0 });
    });
});
