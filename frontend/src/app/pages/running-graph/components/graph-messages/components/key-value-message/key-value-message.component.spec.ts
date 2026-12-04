import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { CopyButtonComponent } from '@shared/components';

import {
    GraphMessage,
    KeyValueMessageData,
    KeyValueMessageEntry,
    MessageType,
} from '../../../../models/graph-session-message.model';
import { KeyValueMessageComponent } from './key-value-message.component';

function entry(overrides: Partial<KeyValueMessageEntry>): KeyValueMessageEntry {
    return {
        key: 'key',
        path: null,
        found: null,
        created: null,
        value: null,
        truncated: false,
        ...overrides,
    };
}

type RenderData = Omit<KeyValueMessageData, 'message_type' | 'table_id' | 'table_name'> & { table_name?: string };

function createFixture(data: RenderData): ComponentFixture<KeyValueMessageComponent> {
    const message: GraphMessage = {
        id: 1,
        session: 1,
        name: 'persist',
        execution_order: 1,
        created_at: '2026-09-26T00:00:00Z',
        metadata: {},
        message_data: { table_name: 'profiles', ...data, table_id: 7, message_type: MessageType.KEY_VALUE },
    };
    const fixture = TestBed.createComponent(KeyValueMessageComponent);
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return fixture;
}

describe('KeyValueMessageComponent', () => {
    // jsdom has no ResizeObserver; the title's overflow tooltip needs one.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    it('copies the full value: pretty JSON for objects and scalars, strings raw, nothing for a truncated prefix', () => {
        const fixture = createFixture({
            mode: 'write',
            deleted_count: null,
            entries: [
                entry({ key: 'a', path: 'variables.a', value: { b: [1] } }),
                entry({ key: 'b', path: 'variables.b', value: 'say "hi"' }),
                entry({ key: 'c', path: 'variables.c', value: 42 }),
                entry({ key: 'd', path: 'variables.d', value: '"cut', truncated: true }),
            ],
        });

        const copyTexts = fixture.debugElement
            .queryAll(By.directive(CopyButtonComponent))
            .map((button) => (button.componentInstance as CopyButtonComponent).text);
        expect(copyTexts).toEqual(['{\n  "b": [\n    1\n  ]\n}', 'say "hi"', '42']);
    });
});
