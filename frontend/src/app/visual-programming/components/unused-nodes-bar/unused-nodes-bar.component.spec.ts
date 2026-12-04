import { TestBed } from '@angular/core/testing';

import { NodeModel } from '../../core/models/node.model';
import { UnusedNodesBarComponent } from './unused-nodes-bar.component';

function render(nodes: NodeModel[]) {
    const fixture = TestBed.createComponent(UnusedNodesBarComponent);
    fixture.componentRef.setInput('nodes', nodes);
    fixture.detectChanges();

    const focused: string[] = [];
    fixture.componentInstance.nodeFocus.subscribe((node) => focused.push(node.id));
    const host = fixture.nativeElement as HTMLElement;
    const click = (label: string) => {
        host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!.click();
        fixture.detectChanges();
    };

    return {
        focused,
        text: () => host.textContent?.replace(/\s+/g, ' ').trim() ?? '',
        next: () => click('Next unused node'),
        previous: () => click('Previous unused node'),
        close: () => click('Close'),
        setNodes: (next: NodeModel[]) => {
            fixture.componentRef.setInput('nodes', next);
            fixture.detectChanges();
        },
    };
}

describe('UnusedNodesBarComponent', () => {
    const first = { id: 'first' } as unknown as NodeModel;
    const second = { id: 'second' } as unknown as NodeModel;

    it('steps through the unused nodes, starting from the last when going back first, and wraps both ways', () => {
        const bar = render([first, second]);

        bar.previous();
        bar.next();
        bar.previous();

        expect(bar.focused).toEqual(['second', 'first', 'second']);
    });

    it('stays closed until a new unused node appears, then stays open', () => {
        const third = { id: 'third' } as unknown as NodeModel;
        const bar = render([first, second]);
        bar.close();

        bar.setNodes([first]);
        expect(bar.text()).toBe('');

        bar.setNodes([first, third]);
        expect(bar.text()).not.toBe('');

        bar.setNodes([first]);
        expect(bar.text()).not.toBe('');
    });
});
