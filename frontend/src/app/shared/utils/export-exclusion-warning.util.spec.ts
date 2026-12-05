import { ExcludedExportItem } from '../models/export-result.model';
import { groupExcludedExportItems } from './export-exclusion-warning.util';

describe('groupExcludedExportItems', () => {
    const item = (entity_type: string, entity_id: number | null, name: string): ExcludedExportItem => ({
        entity_type,
        entity_id,
        name,
    });

    it('counts every item per type, names the ones the user cannot open too, and lists at most five names', () => {
        const grouped = groupExcludedExportItems([
            item('AgentDefinition', 1, 'A'),
            item('Flow', null, 'Hidden flow'),
            item('AgentDefinition', null, 'B'),
            item('AgentDefinition', 3, 'C'),
            ...['A', 'B', 'C', 'D', 'E', 'F'].map((name, index) => item('MCPTool', index, name)),
        ]);

        expect(grouped).toEqual([
            { type: 'AgentDefinition', count: 3, names: ['A', 'B', 'C'] },
            { type: 'Flow', count: 1, names: ['Hidden flow'] },
            { type: 'MCPTool', count: 6, names: ['A', 'B', 'C', 'D', 'E'] },
        ]);
    });
});
