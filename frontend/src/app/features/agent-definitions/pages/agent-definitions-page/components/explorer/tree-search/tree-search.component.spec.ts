import { TestBed } from '@angular/core/testing';

import { TreeSearchComponent } from './tree-search.component';

describe('TreeSearchComponent', () => {
    it('names the box and its placeholder after what it searches', () => {
        const fixture = TestBed.createComponent(TreeSearchComponent);
        fixture.componentRef.setInput('label', 'Search tools');
        fixture.detectChanges();

        const box = (fixture.nativeElement as HTMLElement).querySelector('input')!;

        expect([box.getAttribute('aria-label'), box.placeholder]).toEqual(['Search tools', 'Search tools...']);
    });
});
