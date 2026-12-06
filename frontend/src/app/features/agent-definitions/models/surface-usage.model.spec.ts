import { surfaceUsageTotal } from './surface-usage.model';

describe('surfaceUsageTotal', () => {
    it('counts an agent once however many places it holds, and adds the flows', () => {
        const total = surfaceUsageTotal({
            agents: [
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Every-Place Surface' },
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Realtime (Voice)' },
            ],
            flows: [{ flowId: 7, flowName: 'My flow', nodes: [] }],
        });

        expect(total).toBe(2);
    });

    // An agent or flow the user cannot view arrives by name only, with no id.
    it('counts every hidden agent and flow as its own, never merging them by their null id', () => {
        const total = surfaceUsageTotal({
            agents: [
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Every-Place Surface' },
                { agentId: null, agentName: 'Payroll bot', placeLabel: null },
                { agentId: null, agentName: 'HR bot', placeLabel: null },
            ],
            flows: [
                { flowId: 7, flowName: 'My flow', nodes: [] },
                { flowId: null, flowName: 'Salaries', nodes: [] },
                { flowId: null, flowName: 'Bonuses', nodes: [] },
            ],
        });

        expect(total).toBe(6);
    });
});
