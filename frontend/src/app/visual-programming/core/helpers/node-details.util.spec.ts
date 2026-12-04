import { NodeType } from '@shared/models';

import { hasNodeDetails } from './node-details.util';

describe('hasNodeDetails', () => {
    // A node type missing from the opt-in map still compiles and silently shows no owner or last editor,
    // so a new node type must fail here until it is added (or deliberately listed as without details).
    it('shows authorship for every node type except tool, which has no graph node list', () => {
        const typesWithout = Object.values(NodeType).filter((type) => !hasNodeDetails(type));

        expect(typesWithout).toEqual([NodeType.TOOL]);
    });
});
