import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';

import { JsonViewerComponent } from './json-viewer.component';

describe('JsonViewerComponent', () => {
    it('replaces a cyclic reference with a $ref marker instead of recursing', () => {
        const node: Record<string, unknown> = { name: 'root' };
        node['self'] = node;
        const fixture = TestBed.createComponent(JsonViewerComponent);
        fixture.componentRef.setInput('json', node);
        fixture.componentRef.setInput('expanded', false);
        fixture.detectChanges();

        const values = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll(
                ':scope > .json-viewer > .segment > .segment-main > .segment-value'
            )
        ).map((element) => element.textContent);
        expect(values).toEqual(['"root"', 'Object {"$ref":"$"}']);
    });
});
