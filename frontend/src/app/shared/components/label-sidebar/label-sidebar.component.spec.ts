import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { EMPTY } from 'rxjs';

import { ToolsLabelsStorageService } from '../../../features/tools/services/tools-labels-storage.service';
import { page, TOOL_LABELS } from '../../../features/tools/utils/builtin-tool-labels.testing';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { ResourceCode } from '../../models';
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
