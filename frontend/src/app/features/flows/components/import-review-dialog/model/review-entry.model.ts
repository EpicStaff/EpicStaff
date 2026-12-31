import { FlowNodeListItem } from '@shared/components';

import { ReviewPythonCode } from '../../../../../core/models/review-item.model';

export interface FlowReviewNode extends FlowNodeListItem {
    key: string;
    fieldKeys: string[];
    codes: ReviewPythonCode[];
    fieldLabels: (string | null)[];
    codeFieldCount: number;
    /** Per code field, in the order of `fieldKeys`: the org secrets that field's code reads, by name. */
    fieldSecretNames: string[][];
}

export interface CodeTab {
    label: string;
    fieldKey: string;
}

export interface CodeReviewableEntry {
    kind: 'code';
    title: string;
    fieldKey: string;
    code: ReviewPythonCode;
    codeTabs: CodeTab[];
    /** The org secrets this code reads, by name: a tool's code, or the one code field of its node being viewed. */
    secretNames: string[];
}

export interface McpReviewableEntry {
    kind: 'mcp';
    title: string;
    fieldKey: string;
    name: string;
    transport: string;
    /** The org secrets the tool sends to its address, by name. */
    secretNames: string[];
    warning: string;
}

export interface ConfigField {
    label: string;
    value: string;
    /** An address or connection value the user may want to check elsewhere. */
    copyable: boolean;
}

export interface ConfigReviewableEntry {
    kind: 'config';
    title: string;
    fieldKey: string;
    fields: ConfigField[];
    /** `null` when the config names no host and no secrets: nothing leaves for a place the file chose. */
    warning: string | null;
}

export type ReviewableEntry = CodeReviewableEntry | McpReviewableEntry | ConfigReviewableEntry;
