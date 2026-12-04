import { surfaceUsageTotal } from './surface-usage.model';

describe('surfaceUsageTotal', () => {
    it('counts an agent once however many places it holds, and adds flows and the rows hidden from the user', () => {
        const total = surfaceUsageTotal({
            agents: [
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Every-Place Surface' },
                { agentId: 1, agentName: 'Researcher', placeLabel: 'Realtime (Voice)' },
            ],
            flows: [{ flowId: 7, flowName: 'My flow', nodes: [] }],
            hiddenAgentCount: 2,
            hiddenFlowCount: 1,
        });

        expect(total).toBe(5);
    });
});
