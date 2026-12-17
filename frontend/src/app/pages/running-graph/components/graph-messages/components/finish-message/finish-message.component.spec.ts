import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { JsonViewerComponent } from '@shared/components';

import {
    FinishOutput,
    FinishStopReason,
    GraphMessage,
    MessageType,
} from '../../../../models/graph-session-message.model';
import { FinishMessageComponent } from './finish-message.component';

/** The object shown in the schema-validated output block, or undefined when the block is not shown. */
function shownSchemaOutput(output: FinishOutput): unknown {
    const fixture = TestBed.createComponent(FinishMessageComponent);
    fixture.componentInstance.message = {
        id: 1,
        session: 314,
        name: 'Weather report #12',
        execution_order: 3,
        created_at: '2026-12-14T10:00:00Z',
        message_data: { message_type: MessageType.FINISH, output, state: {} },
        metadata: {},
    } as GraphMessage;
    fixture.detectChanges();

    const viewer = fixture.debugElement.query(By.css('.schema-output-container app-json-viewer'));
    return viewer ? (viewer.componentInstance as JsonViewerComponent).json : undefined;
}

describe('FinishMessageComponent schema-validated output', () => {
    const CITIES = { cities: [{ name: 'Kyiv' }, { name: 'Lviv' }] };

    beforeEach(() => TestBed.configureTestingModule({ imports: [FinishMessageComponent] }));

    it.each<{ case: string; stopReason: FinishStopReason }>([
        { case: 'a run that satisfied the schema', stopReason: 'schema_satisfied' },
        { case: 'a run cut off by the tool-call limit', stopReason: 'max_tool_calls_reached' },
    ])('shows the structured output of $case', ({ stopReason }) => {
        const output: FinishOutput = {
            message: JSON.stringify(CITIES),
            stop_reason: stopReason,
            structured_output: CITIES,
        };

        expect(shownSchemaOutput(output)).toEqual(CITIES);
    });

    it.each([
        { case: 'no structured output', structuredOutput: undefined },
        { case: 'a null structured output', structuredOutput: null },
    ])('shows no schema block for $case, even when the message is JSON', ({ structuredOutput }) => {
        const output: FinishOutput = {
            message: JSON.stringify(CITIES),
            stop_reason: 'schema_satisfied',
            structured_output: structuredOutput,
        };

        expect(shownSchemaOutput(output)).toBeUndefined();
    });
});
