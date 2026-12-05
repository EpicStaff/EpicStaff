import { SessionTrigger } from '../../services/flows-sessions.service';
import { getHiddenStartedByFlowText, getStartedByFlowLink } from './trigger-display.constants';

describe('the "Started by flow" of a session', () => {
    it.each<{
        case: string;
        trigger: SessionTrigger;
        link: { text: string; route: (string | number)[] } | null;
        hiddenText: string | null;
    }>([
        {
            case: 'a visible starting flow is linked by name',
            trigger: {
                trigger_type: 'dispatched_by_flow',
                trigger_id: 41,
                triggered_by_session_graph_id: 8,
                triggered_by_session_graph_name: 'Billing',
            },
            link: { text: 'Started by flow Billing (session #41)', route: ['/graph', 8, 'session', 41] },
            hiddenText: null,
        },
        {
            case: 'a hidden starting flow is named, not linked',
            trigger: {
                trigger_type: 'dispatched_by_flow',
                trigger_id: 41,
                triggered_by_session_graph_id: null,
                triggered_by_session_graph_name: 'Billing',
            },
            link: null,
            hiddenText: 'Started by flow Billing',
        },
        {
            case: 'a starting flow without a name or id gets neither',
            trigger: {
                trigger_type: 'dispatched_by_flow',
                trigger_id: 41,
                triggered_by_session_graph_id: null,
                triggered_by_session_graph_name: null,
            },
            link: null,
            hiddenText: null,
        },
        {
            case: 'another trigger type gets neither',
            trigger: { trigger_type: 'webhook', trigger_id: 3, triggered_by_session_graph_name: 'Billing' },
            link: null,
            hiddenText: null,
        },
    ])('$case', ({ trigger, link, hiddenText }) => {
        const shownLink = getStartedByFlowLink(trigger);
        expect(shownLink && { text: shownLink.text, route: shownLink.route }).toEqual(link);
        expect(getHiddenStartedByFlowText(trigger)).toBe(hiddenText);
    });
});
