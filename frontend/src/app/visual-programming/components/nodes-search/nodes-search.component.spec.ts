import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { NodeModel } from '../../core/models/node.model';
import { NodesSearchComponent } from './nodes-search.component';

describe('NodesSearchComponent', () => {
    it('lists nodes of the same name by number, finds one by its number and selects it on Enter', () => {
        const fetchNode = (id: string, nodeNumber: number) =>
            ({ id, type: NodeType.PYTHON, node_name: 'Fetch', nodeNumber, data: {} }) as unknown as NodeModel;
        const fixture = TestBed.createComponent(NodesSearchComponent);
        fixture.componentRef.setInput('nodes', [fetchNode('a', 4), fetchNode('b', 7)]);
        fixture.detectChanges();
        (fixture.nativeElement.querySelector('.search-button') as HTMLButtonElement).click();
        fixture.detectChanges();
        const chosen: string[] = [];
        fixture.componentInstance.nodeSelected.subscribe((selected) => chosen.push(selected.id));
        const labels = (): string[] =>
            Array.from<HTMLElement>(fixture.nativeElement.querySelectorAll('.node-description')).map((label) =>
                label.textContent!.trim()
            );
        const input: HTMLInputElement = fixture.nativeElement.querySelector('.search-input');

        expect(labels()).toEqual(['Fetch #4', 'Fetch #7']);

        input.value = '#7';
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        expect(labels()).toEqual(['Fetch #7']);

        for (const key of ['ArrowDown', 'Enter']) {
            input.dispatchEvent(new KeyboardEvent('keydown', { key, code: key, bubbles: true, cancelable: true }));
            fixture.detectChanges();
        }
        expect(chosen).toEqual(['b']);
    });
});
