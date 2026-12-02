import { FormControl } from '@angular/forms';

import { TableRow } from '../../../../../shared/components/dynamic-table/dynamic-table.models';
import { ToolVariable } from './tool-variable.model';
import { createCellExtraValidators, validateVariablesTree } from './tool-variable.validation';

function userInput(fields: Partial<ToolVariable>): ToolVariable {
    return {
        name: 'db_uri',
        type: 'string',
        description: '',
        input_type: 'user_input',
        required: true,
        default_value: null,
        ...fields,
    };
}

function valueErrors(type: string, value: unknown): unknown {
    const validators = createCellExtraValidators('user_input')(
        { data: { type } } as unknown as TableRow,
        'default_value'
    );
    const control = new FormControl(value, validators);
    return control.errors;
}

describe('user_input values', () => {
    it('may be left empty: each surface connection of the tool sets them', () => {
        expect(validateVariablesTree([userInput({ default_value: null })])).toBe(true);
        expect(validateVariablesTree([userInput({ default_value: '' })])).toBe(true);
        expect(valueErrors('string', '')).toBeNull();
        expect(valueErrors('integer', null)).toBeNull();
    });

    it('still have to match their type when given', () => {
        expect(valueErrors('integer', 'twelve')).toEqual({ invalidInteger: true });
        expect(valueErrors('boolean', 'maybe')).toEqual({ invalidBoolean: true });
    });

    it('still need at least one field when they are objects', () => {
        expect(validateVariablesTree([userInput({ type: 'object', children: [] })])).toBe(false);
    });
});
