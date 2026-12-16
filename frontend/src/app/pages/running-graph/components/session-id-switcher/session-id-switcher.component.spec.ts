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

describe('SessionIdSwitcherComponent arrows', () => {
    function createSwitcher(previousSessionId: number | null, nextSessionId: number | null) {
        const switcher = new SessionIdSwitcherComponent();
        switcher.sessions = [];
        switcher.selectedSessionId = '241';
        switcher.previousSessionId = previousSessionId;
        switcher.nextSessionId = nextSessionId;
        const selected: string[] = [];
        switcher.sessionSelected.subscribe((id) => selected.push(id));
        return { switcher, selected };
    }

    it('opens the neighbour sessions of a session outside the loaded list', () => {
        const { switcher, selected } = createSwitcher(236, 240);

        switcher.goToPreviousSession();
        switcher.goToNextSession();

        expect(selected).toEqual(['236', '240']);
    });

    it('disables the arrows when there is no neighbour session', () => {
        const { switcher, selected } = createSwitcher(null, null);

        switcher.goToPreviousSession();
        switcher.goToNextSession();

        expect([switcher.hasPreviousSession, switcher.hasNextSession]).toEqual([false, false]);
        expect(selected).toEqual([]);
    });
});
