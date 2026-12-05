import { OverlayContainer } from '@angular/cdk/overlay';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode } from '@shared/models';
import { LABELS_STORE } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ToolsLabelsStorageService } from '../../../../services/tools-labels-storage.service';
import { ToolCardComponent } from './tool-card.component';
import { ToolCardMenuActionEvent, ToolCardVM } from './tool-card.model';

// jsdom has no ResizeObserver; the overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

const CUSTOM_TOOL: ToolCardVM = {
    id: 3,
    kind: 'custom',
    name: 'Local/Remote GitHub Search Tool',
    description: 'Searches GitHub',
    labelIds: [],
    favorite: false,
    builtIn: false,
};

interface Rendered {
    fixture: ComponentFixture<ToolCardComponent>;
    overlay: HTMLElement;
    emitted: ToolCardMenuActionEvent[];
}

function render(tool: ToolCardVM, canWrite = true): Rendered {
    const labels = { labels: signal([]), labelTree: signal([]), loadLabels: () => of([]) };
    TestBed.configureTestingModule({
        providers: [
            { provide: PermissionsService, useValue: { can: () => canWrite } },
            { provide: ToolsLabelsStorageService, useValue: labels },
            { provide: LABELS_STORE, useValue: labels },
        ],
    });
    const fixture = TestBed.createComponent(ToolCardComponent);
    fixture.componentRef.setInput('tool', tool);
    const emitted: Rendered['emitted'] = [];
    fixture.componentInstance.menuAction.subscribe((event) => emitted.push(event));
    fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    return { fixture, overlay, emitted };
}

function openMenu(fixture: ComponentFixture<ToolCardComponent>): void {
    (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.menu-btn')!.click();
    fixture.detectChanges();
}

function menuItems(overlay: HTMLElement): HTMLButtonElement[] {
    return Array.from(overlay.querySelectorAll<HTMLButtonElement>('.menu-item'));
}

function menuItem(overlay: HTMLElement, label: string): HTMLButtonElement {
    return menuItems(overlay).find((item) => item.textContent?.trim() === label)!;
}

describe('ToolCardComponent menu permissions', () => {
    it('offers a user who can only read tools no write actions', () => {
        const { fixture, overlay } = render(CUSTOM_TOOL, false);
        openMenu(fixture);

        expect(menuItems(overlay).map((item) => item.textContent?.trim())).toEqual([
            'Show used places',
            'View details',
        ]);
    });

    it.each([
        ['does nothing for a tool this user may not copy', 'This code reads secrets.', []],
        ['emits duplicate for a tool this user may copy', undefined, ['duplicate']],
    ])('%s', (_name, copyBlockedReason, expectedActions) => {
        const { fixture, overlay, emitted } = render({ ...CUSTOM_TOOL, copyBlockedReason });
        openMenu(fixture);

        menuItem(overlay, 'Duplicate').click();
        fixture.detectChanges();

        expect(emitted.map((event) => event.action)).toEqual(expectedActions);
    });
});

describe('ToolCardComponent menu by the actions on this tool', () => {
    // "Manage labels" edits the tool, so Edit on it decides.
    it.each([
        {
            case: 'without Edit hides Manage labels',
            actions: [ActionCode.Read, ActionCode.Export, ActionCode.Delete],
            menu: ['Duplicate', 'Export', 'Show used places', 'Who has access', 'View details', 'Delete'],
        },
        {
            case: 'with only Edit shows Manage labels',
            actions: [ActionCode.Read, ActionCode.Update],
            menu: ['Duplicate', 'Manage labels', 'Show used places', 'Who has access', 'View details'],
        },
    ])('a tool $case, though the role grants every action on tools', ({ actions, menu }) => {
        const { fixture, overlay } = render({ ...CUSTOM_TOOL, entity_actions_allowed: actions });
        openMenu(fixture);

        expect(menuItems(overlay).map((item) => item.textContent?.trim())).toEqual(menu);
    });
});
