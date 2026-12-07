import { FlowNodeListItem } from '@shared/components';

import { ReviewPythonCode } from '../../../../../core/models/review-item.model';

export interface FlowReviewNode extends FlowNodeListItem {
    key: string;
    fieldKeys: string[];
    codes: ReviewPythonCode[];
    fieldLabels: (string | null)[];
    codeFieldCount: number;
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
}

export interface McpReviewableEntry {
    kind: 'mcp';
    title: string;
    fieldKey: string;
    name: string;
    transport: string;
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
