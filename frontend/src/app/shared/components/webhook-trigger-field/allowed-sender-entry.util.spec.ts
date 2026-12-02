import {
    allowedSenderEntryError,
    displayedSenderEntry,
    EVERY_ADDRESS_SENDER_ENTRY_MESSAGE,
    INVALID_SENDER_ENTRY_MESSAGE,
    isRepeatedSenderEntry,
    senderEntryKey,
} from './allowed-sender-entry.util';

describe('allowedSenderEntryError', () => {
    // Everything here is stored by the backend's `ipaddress.ip_network(entry, strict=False)` or left to it.
    it.each([
        '203.0.113.7',
        '0.0.0.0',
        '255.255.255.255',
        '10.0.0.0/8',
        '10.1.2.3/8',
        '203.0.113.7/32',
        '0.0.0.0/1',
        '::/1',
        '10.0.0.0/255.0.0.0',
        '10.0.0.0/0.255.255.255',
        '10.0.0.0/08',
        '2001:db8::1',
        '2001:DB8::1/128',
        '2001:db8::/32',
        '::',
        '::1',
        '1::',
        '1:2:3:4:5:6:7:8',
        '1:2:3:4:5:6:7::',
        '::ffff:192.0.2.1',
        '::1.2.3.4',
        '1:2:3:4:5:6:192.0.2.1',
        'fe80::1%eth0',
        'preset:telegram',
        'Preset:Telegram',
        'preset:slack',
        '  203.0.113.7  ',
    ])('accepts %j', (entry) => {
        expect(allowedSenderEntryError(entry)).toBeNull();
    });

    it.each([
        'abc',
        'localhost',
        '10.0.0',
        '10.0.0.0.0',
        '10.0.0.300',
        '010.0.0.1',
        '10.0.0.-1',
        '10.0.0.0/33',
        '10.0.0.0/',
        '10.0.0.0/8/8',
        '10.0.0.0/abc',
        '1:2:3:4:5:6:7:8:9',
        '1:2:3:4:5:6:7',
        '1:2:3:4:5:6:7:8::',
        '1::2:3:4:5:6:7:8',
        '1::2::3',
        ':::',
        '1:2:3:4:5:6:7:8:',
        '12345::1',
        'g::1',
        '192.0.2.1::',
        '2001:db8::/129',
        'fe80::1%',
        'fe80::1%a%b',
        'https://203.0.113.7',
    ])('refuses %j', (entry) => {
        expect(allowedSenderEntryError(entry)).toBe(INVALID_SENDER_ENTRY_MESSAGE);
    });

    // The backend refuses these too: a sender list that admits everyone is Any sender.
    it.each(['0.0.0.0/0', '10.0.0.0/0', '10.0.0.0/00', '1.2.3.4/0.0.0.0', '::/0', '2001:db8::1/0'])(
        'refuses %j as a range that covers every address',
        (entry) => {
            expect(allowedSenderEntryError(entry)).toBe(EVERY_ADDRESS_SENDER_ENTRY_MESSAGE);
        }
    );
});

describe('displayedSenderEntry', () => {
    it.each([
        ['203.0.113.7/32', '203.0.113.7'],
        ['2001:db8::1/128', '2001:db8::1'],
        ['10.0.0.0/8', '10.0.0.0/8'],
        ['2001:db8::/32', '2001:db8::/32'],
        ['preset:telegram', 'preset:telegram'],
        ['203.0.113.7', '203.0.113.7'],
    ])('shows the stored %j as %j', (stored, displayed) => {
        expect(displayedSenderEntry(stored)).toBe(displayed);
    });
});

describe('senderEntryKey', () => {
    it.each<[string, string, boolean]>([
        ['10.0.0.1', '10.0.0.1/32', true],
        ['2001:DB8::1', '2001:db8::1/128', true],
        ['preset:telegram', 'Preset:Telegram', true],
        ['10.0.0.0', '10.0.0.0/8', false],
    ])('%j and %j count as one entry: %s', (first, second, isSame) => {
        expect(senderEntryKey(first) === senderEntryKey(second)).toBe(isSame);
    });
});

describe('isRepeatedSenderEntry', () => {
    it.each<[string, string[], boolean]>([
        ['10.0.0.1', ['10.0.0.1'], true],
        ['10.0.0.1', ['10.0.0.1/32'], true],
        ['10.0.0.1/32', ['203.0.113.7', '10.0.0.1'], true],
        ['2001:DB8::1', ['2001:db8::1/128'], true],
        [' 10.0.0.0/8', ['10.0.0.0/8 '], true],
        ['preset:telegram', ['Preset:Telegram'], true],
        ['10.0.0.0', ['10.0.0.0/8'], false],
        ['10.0.0.1', ['10.0.0.2'], false],
        ['10.0.0.1', [], false],
    ])('%j after %j: %s', (entry, entriesAbove, isRepeated) => {
        expect(isRepeatedSenderEntry(entry, entriesAbove)).toBe(isRepeated);
    });
});
