import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';

import { ToastService } from '../../../services/notifications';
import { JsonEditorComponent } from './json-editor.component';

describe('JsonEditorComponent', () => {
    let fixture: ComponentFixture<JsonEditorComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            imports: [JsonEditorComponent],
            providers: [{ provide: ToastService, useValue: { success: vi.fn() } }],
        });
        // Monaco does not run in jsdom: render its host element as an unknown custom element instead.
        TestBed.overrideComponent(JsonEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(JsonEditorComponent);
    });

    it('treats empty content as valid only when empty is allowed', () => {
        const validity: boolean[] = [];
        fixture.componentInstance.validationChange.subscribe((valid) => validity.push(valid));

        fixture.componentInstance.onJsonChange('');
        fixture.componentRef.setInput('allowEmpty', true);
        fixture.componentInstance.onJsonChange('  ');

        expect(validity).toEqual([false, true]);
    });
});
