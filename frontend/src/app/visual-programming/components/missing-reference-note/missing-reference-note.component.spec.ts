import { Component, input } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { FieldName } from '../../utils/diff';
import { MissingReferenceNoteComponent } from './missing-reference-note.component';
import { missingReference, provideChangesTabDiff, shownMissingReferenceNotes } from './missing-reference-note.testing';

/** A panel field with its note under it. */
@Component({
    imports: [MissingReferenceNoteComponent],
    template: '<app-missing-reference-note [fields]="fields()" />',
})
class FieldWithNoteComponent {
    readonly fields = input.required<readonly FieldName[]>();
}

describe('MissingReferenceNoteComponent', () => {
    it('renders a stored name as text, never as markup', () => {
        TestBed.configureTestingModule({
            providers: [
                provideChangesTabDiff({
                    missingReferences: [missingReference('key_value_table', '<img src=x onerror=alert(1)>')],
                }),
            ],
        });
        const fixture = TestBed.createComponent(FieldWithNoteComponent);
        fixture.componentRef.setInput('fields', ['key_value_table']);
        fixture.detectChanges();
        const root: HTMLElement = fixture.nativeElement;

        expect(shownMissingReferenceNotes(root).map(({ text }) => text)).toEqual([
            'This version uses the table <img src=x onerror=alert(1)>; it no longer exists.',
        ]);
        expect(root.querySelector('img')).toBeNull();
    });
});
