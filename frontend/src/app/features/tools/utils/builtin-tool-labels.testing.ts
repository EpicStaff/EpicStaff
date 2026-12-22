import { GetPythonCodeToolRequest, LabelColor, LabelDto } from '@shared/models';

export const STORAGE = 101;
export const STORAGE_READ = 102;
export const STORAGE_WRITE = 103;
export const WEB = 104;
export const ALPHA = 201;
export const ZETA = 202;

function toolLabel(id: number, name: string, parent: number | null, fullPath: string, builtIn: boolean): LabelDto {
    return {
        id,
        name,
        parent,
        full_path: fullPath,
        created_at: '',
        metadata: { color: builtIn ? LabelColor.Default : LabelColor.Purple },
        built_in: builtIn,
    } as LabelDto;
}

/**
 * The Tool labels as `GET /api/tool-labels/` returns them: the built-in labels first, then the organization's own.
 * The names are chosen so that a sort by name would mix the two groups (Alpha < Storage < Web < Zeta).
 */
export const TOOL_LABELS: LabelDto[] = [
    toolLabel(STORAGE, 'Storage', null, 'Storage', true),
    toolLabel(STORAGE_READ, 'Read', STORAGE, 'Storage/Read', true),
    toolLabel(STORAGE_WRITE, 'Write', STORAGE, 'Storage/Write', true),
    toolLabel(WEB, 'Web', null, 'Web', true),
    toolLabel(ALPHA, 'Alpha', null, 'Alpha', false),
    toolLabel(ZETA, 'Zeta', null, 'Zeta', false),
];

/** A Python tool as `GET /api/python-code-tool/` returns it, with its organization and built-in labels. */
export function pythonTool(
    id: number,
    name: string,
    options: { builtIn?: boolean; labels?: number[]; builtInLabels?: number[] } = {}
): GetPythonCodeToolRequest {
    return {
        id,
        name,
        description: '',
        built_in: options.builtIn ?? false,
        labels: options.labels ?? [],
        built_in_labels: options.builtInLabels ?? [],
    } as Partial<GetPythonCodeToolRequest> as GetPythonCodeToolRequest;
}

/** Built-in tools carrying one built-in label each, and two custom tools: one with an org label, one with none. */
export const FILE_INFO = pythonTool(1, 'File Info Tool', { builtIn: true, builtInLabels: [STORAGE_READ] });
export const FILE_CREATE = pythonTool(2, 'File Create Tool', {
    builtIn: true,
    labels: [ALPHA],
    builtInLabels: [STORAGE_WRITE],
});
export const WEB_FETCH = pythonTool(3, 'Web Fetch Tool', { builtIn: true, builtInLabels: [WEB] });
export const MY_TOOL = pythonTool(4, 'My Tool', { labels: [ALPHA] });
export const BARE_TOOL = pythonTool(5, 'Bare Tool');

export const PYTHON_TOOLS = [FILE_INFO, FILE_CREATE, WEB_FETCH, MY_TOOL, BARE_TOOL];

export const page = <T>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
