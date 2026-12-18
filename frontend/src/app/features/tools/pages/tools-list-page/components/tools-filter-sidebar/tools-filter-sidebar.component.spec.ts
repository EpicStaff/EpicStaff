import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { ConfigService } from '../../../../../../services/config';
import { ToolsLabelsStorageService } from '../../../../services/tools-labels-storage.service';
import { page, TOOL_LABELS } from '../../../../utils/builtin-tool-labels.testing';
import { ToolsFilterSidebarComponent } from './tools-filter-sidebar.component';

// jsdom has no ResizeObserver; the overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

/** The name of the option an element sits in: the nearest ancestor holding a checkbox. */
function optionNameOf(element: HTMLElement): string | null {
    return element.closest('label')?.querySelector('.checkbox-enum__label')?.textContent?.trim() ?? null;
}

describe('ToolsFilterSidebarComponent Labels filter', () => {
    it('lists labels by full path, built-in labels first with a "Built-in label" lock', () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        const backend = TestBed.inject(HttpTestingController);
        TestBed.inject(ToolsLabelsStorageService).loadLabels().subscribe();
        backend.expectOne('/api/tool-labels/').flush(page(TOOL_LABELS));
        const fixture = TestBed.createComponent(ToolsFilterSidebarComponent);
        fixture.detectChanges();
        const host = fixture.nativeElement as HTMLElement;

        const groupButton = Array.from(host.querySelectorAll('button')).find(
            (button) => button.textContent?.trim() === 'Labels'
        )!;
        groupButton.click();
        fixture.detectChanges();
        const labelsGroup = groupButton.closest('app-tools-filter-group')!;
        const options = Array.from(labelsGroup.querySelectorAll('label')).map((option) =>
            option.querySelector('.checkbox-enum__label')?.textContent?.trim()
        );
        const accessibleNames = Array.from(labelsGroup.querySelectorAll('input[type="checkbox"]')).map((box) =>
            box.getAttribute('aria-label')
        );
        const locked = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .filter((element) => element.injector.get(MatTooltip).message === 'Built-in label')
            .map((element) => optionNameOf(element.nativeElement as HTMLElement));

        expect(options).toEqual(['Storage', 'Storage/Read', 'Storage/Write', 'Web', 'Alpha', 'Zeta']);
        expect(locked).toEqual(['Storage', 'Storage/Read', 'Storage/Write', 'Web']);
        expect(accessibleNames).toEqual([
            'Storage, built-in label',
            'Storage/Read, built-in label',
            'Storage/Write, built-in label',
            'Web, built-in label',
            'Alpha',
            'Zeta',
        ]);
    });
});
