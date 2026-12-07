import { ComponentFixture, TestBed } from '@angular/core/testing';

import { FlowNodeListComponent, NodeListItem } from './flow-node-list.component';

const LABELS = { file: 'File', folder: 'Folder' };

/** A folder tree: docs/ holds a.md, then b.pdf at the top. */
const TREE: NodeListItem[] = [
    { name: 'docs/', nodeType: 'folder', key: 'docs/', depth: 0 },
    { name: 'a.md', nodeType: 'file', key: 'docs/a.md', depth: 1 },
    { name: 'b.pdf', nodeType: 'file', key: 'b.pdf', depth: 0 },
];

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here (as in app-select) need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('FlowNodeListComponent', () => {
    let fixture: ComponentFixture<FlowNodeListComponent<NodeListItem>>;

    function render(inputs: Record<string, unknown>): HTMLElement {
        fixture = TestBed.createComponent(FlowNodeListComponent<NodeListItem>);
        fixture.componentRef.setInput('nodeTypeLabels', LABELS);
        fixture.componentRef.setInput('expanded', true);
        for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    /** Types into the list's search field, as the user does. */
    function search(element: HTMLElement, text: string): void {
        const field = element.querySelector<HTMLInputElement>('app-search input')!;
        field.value = text;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function shownNames(element: HTMLElement): string[] {
        return Array.from(
            element.querySelectorAll('.flow-node-list__node-name'),
            (name) => name.textContent?.trim() ?? ''
        );
    }

    it('finds an item inside a closed branch by search, and shows the closed tree again once the search is cleared', () => {
        const element = render({ nodes: TREE, tree: true });
        expect(shownNames(element)).toEqual(['docs/', 'b.pdf']);

        search(element, 'a.md');
        expect(shownNames(element)).toEqual(['a.md']);

        search(element, '');
        expect(shownNames(element)).toEqual(['docs/', 'b.pdf']);
    });
});
