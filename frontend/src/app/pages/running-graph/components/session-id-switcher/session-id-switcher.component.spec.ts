import { SessionIdSwitcherComponent } from './session-id-switcher.component';

describe('SessionIdSwitcherComponent label', () => {
    it.each([
        ['names the open session when it is not in the loaded list', '241', 'ID 241'],
        ['shows a dash when no session is open', null, 'ID -'],
    ])('%s', (_case, selectedSessionId, label) => {
        const switcher = new SessionIdSwitcherComponent();
        switcher.sessions = [];
        switcher.selectedSessionId = selectedSessionId;

        expect(switcher.selectedSessionLabel).toBe(label);
    });
});
