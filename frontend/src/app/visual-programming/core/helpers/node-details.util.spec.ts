import { NodeType } from '@shared/models';

import { hasNodeDetails } from './node-details.util';

describe('hasNodeDetails', () => {
    // A node type missing from the opt-in map still compiles and silently shows no owner or last editor,
    // so a new node type must fail here until it is added.
    it('shows authorship for every node type', () => {
        const typesWithout = Object.values(NodeType).filter((type) => !hasNodeDetails(type));

        expect(typesWithout).toEqual([]);
    });
});
