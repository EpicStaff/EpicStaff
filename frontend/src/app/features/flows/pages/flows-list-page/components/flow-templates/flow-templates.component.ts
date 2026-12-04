import { ChangeDetectionStrategy, Component, OnInit } from '@angular/core';

@Component({
    selector: 'app-flow-templates',
    template: `<p data-test="flows-templates-empty">No templates available yet.</p>`,
    changeDetection: ChangeDetectionStrategy.Eager,
    styles: ['p { color: #ccc; padding: 1rem; }'],
})
export class FlowTemplatesComponent implements OnInit {
    constructor() {}
    ngOnInit(): void {}
}
