import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { LABELS_STORE } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { ToolsLabelsStorageService } from '../../../../services/tools-labels-storage.service';
import { page, TOOL_LABELS } from '../../../../utils/builtin-tool-labels.testing';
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

describe('ToolCardComponent labels menu', () => {
    it("offers only the organization's labels, never a built-in one", () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: LABELS_STORE, useExisting: ToolsLabelsStorageService },
            ],
        });
        const backend = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(ToolCardComponent);
        fixture.componentRef.setInput('tool', { ...CUSTOM_TOOL, builtIn: true });
        fixture.detectChanges();
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        openMenu(fixture);
        Array.from(overlay.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'))
            .find((item) => item.textContent?.trim() === 'Manage labels')!
            .click();
        backend.match('/api/tool-labels/').forEach((request) => request.flush(page(TOOL_LABELS)));
        fixture.detectChanges();

        const offered = Array.from(overlay.querySelectorAll('input[type="checkbox"]')).map((box) =>
            box.getAttribute('aria-label')
        );

        expect(offered).toEqual(['Alpha', 'Zeta']);
    });
});
