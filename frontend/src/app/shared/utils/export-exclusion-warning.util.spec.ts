import { ExcludedExportItem } from '../models/export-result.model';
import { groupExcludedExportItems } from './export-exclusion-warning.util';

describe('groupExcludedExportItems', () => {
    const item = (entity_type: string, entity_id: number, name: string | null): ExcludedExportItem => ({
        entity_type,
        entity_id,
        name,
    });

    it('counts every item per type and lists at most five names the user may see', () => {
        const grouped = groupExcludedExportItems([
            item('AgentDefinition', 1, 'A'),
            item('Flow', 7, null),
            item('AgentDefinition', 2, null),
            item('AgentDefinition', 3, 'C'),
            ...['A', 'B', 'C', 'D', 'E', 'F'].map((name, index) => item('MCPTool', index, name)),
        ]);

        expect(grouped).toEqual([
            { type: 'AgentDefinition', count: 3, names: ['A', 'C'] },
            { type: 'Flow', count: 1, names: [] },
            { type: 'MCPTool', count: 6, names: ['A', 'B', 'C', 'D', 'E'] },
        ]);
    });
});
