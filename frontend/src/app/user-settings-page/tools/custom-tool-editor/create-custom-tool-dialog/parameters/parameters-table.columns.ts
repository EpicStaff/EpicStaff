import { Validators } from '@angular/forms';

import { TableColumnDef } from '../../../../../shared/components/dynamic-table/dynamic-table.models';
import {
    DESCRIPTION_MAX_LENGTH,
    NAME_MAX_LENGTH,
    PYTHON_IDENTIFIER_PATTERN,
    VariableSectionConfig,
} from './tool-variable.model';

const NAME_VALIDATORS = [
    Validators.required,
    Validators.maxLength(NAME_MAX_LENGTH),
    Validators.pattern(PYTHON_IDENTIFIER_PATTERN),
];
const NAME_ERROR_MESSAGES = {
    required: 'Name is required.',
    maxlength: `Name must be ${NAME_MAX_LENGTH} characters or fewer.`,
    pattern: 'Name must start with a letter and contain only letters, digits, or underscores.',
};

const DESCRIPTION_VALIDATORS = [Validators.maxLength(DESCRIPTION_MAX_LENGTH)];
const DESCRIPTION_ERROR_MESSAGES = {
    maxlength: `Description must be ${DESCRIPTION_MAX_LENGTH} characters or fewer.`,
};

const TYPE_OPTIONS = [
    { name: 'string', value: 'string' },
    { name: 'integer', value: 'integer' },
    { name: 'number', value: 'number' },
    { name: 'boolean', value: 'boolean' },
    { name: 'object', value: 'object' },
    { name: 'array', value: 'array' },
];

const DEFAULT_VALUE_ERROR_MESSAGES = {
    invalidNumber: 'Default value must be a valid number.',
    invalidInteger: 'Default value must be a whole number.',
    invalidBoolean: 'Default value must be "true" or "false".',
};

const USER_INPUT_VALUE_ERROR_MESSAGES = {
    ...DEFAULT_VALUE_ERROR_MESSAGES,
    objectChildrenRequired: 'Object must have at least one valid nested field.',
};

const NAME_COLUMN: TableColumnDef = {
    key: 'name',
    header: 'Name',
    type: 'input',
    width: '140px',
    placeholder: 'variable_name',
    required: true,
    unique: true,
    uniqueErrorMessage: 'Variable names must be unique.',
    validators: NAME_VALIDATORS,
    errorMessages: NAME_ERROR_MESSAGES,
};

const TYPE_COLUMN: TableColumnDef = {
    key: 'type',
    header: 'Type',
    type: 'select',
    width: '120px',
    options: TYPE_OPTIONS,
    defaultValue: 'string',
};

const DESCRIPTION_COLUMN: TableColumnDef = {
    key: 'description',
    header: 'Description',
    type: 'input',
    width: '380px',
    // Absorbs the spare width, so Required stays exactly as wide as its header.
    grow: true,
    placeholder: 'What this variable is for',
    validators: DESCRIPTION_VALIDATORS,
    errorMessages: DESCRIPTION_ERROR_MESSAGES,
};

const INDEX_COLUMN: TableColumnDef = {
    key: 'name',
    header: '#',
    type: 'input',
    width: '64px',
};

export const USER_INPUT_COLUMN_DEFS = [
    NAME_COLUMN,
    TYPE_COLUMN,
    {
        key: 'default_value',
        header: 'Value',
        type: 'input',
        width: '260px',
        // Left empty, the value is set by each surface connection of the tool.
        placeholder: 'Set per connection',
        errorMessages: USER_INPUT_VALUE_ERROR_MESSAGES,
    },
    DESCRIPTION_COLUMN,
    // Required with an empty value: every surface connection of the tool must set it.
    { key: 'required', header: 'Required', type: 'checkbox', fitHeader: true },
] satisfies TableColumnDef[];

export const AGENT_INPUT_COLUMN_DEFS = [
    NAME_COLUMN,
    TYPE_COLUMN,
    {
        key: 'default_value',
        header: 'Default Value',
        type: 'input',
        width: '260px',
        placeholder: '',
        errorMessages: DEFAULT_VALUE_ERROR_MESSAGES,
    },
    DESCRIPTION_COLUMN,
    { key: 'required', header: 'Required', type: 'checkbox', fitHeader: true },
] satisfies TableColumnDef[];

export const MIXED_COLUMN_DEFS = [
    NAME_COLUMN,
    TYPE_COLUMN,
    {
        key: 'default_value',
        header: 'Default Value',
        type: 'input',
        width: '260px',
        placeholder: '',
        errorMessages: DEFAULT_VALUE_ERROR_MESSAGES,
    },
    DESCRIPTION_COLUMN,
] satisfies TableColumnDef[];

export const VARIABLE_SECTIONS = [
    { inputType: 'user_input', label: 'Tool values', icon: 'user', columnDefs: USER_INPUT_COLUMN_DEFS },
    { inputType: 'agent_input', label: 'Agent values', icon: 'agent', columnDefs: AGENT_INPUT_COLUMN_DEFS },
    {
        inputType: 'mixed',
        label: 'Tool values the agent can change',
        icon: 'mixed-input',
        columnDefs: MIXED_COLUMN_DEFS,
    },
] as const satisfies readonly VariableSectionConfig[];

export const VALUE_EDITOR_COLUMN_DEFS = [
    INDEX_COLUMN,
    TYPE_COLUMN,
    {
        key: 'default_value',
        header: 'Value',
        type: 'input',
        width: '320px',
        placeholder: '',
        errorMessages: DEFAULT_VALUE_ERROR_MESSAGES,
    },
] satisfies TableColumnDef[];
