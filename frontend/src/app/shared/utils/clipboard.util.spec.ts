import { writeClipboardText } from './clipboard.util';

describe('writeClipboardText', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        Reflect.deleteProperty(navigator, 'clipboard');
    });

    it('writes promised text as a ClipboardItem at once where supported', async () => {
        const write = vi.fn(() => Promise.resolve());
        const items: Record<string, Promise<Blob>>[] = [];
        vi.stubGlobal(
            'ClipboardItem',
            class {
                constructor(data: Record<string, Promise<Blob>>) {
                    items.push(data);
                }
            }
        );
        Object.defineProperty(navigator, 'clipboard', { value: { write, writeText: vi.fn() }, configurable: true });

        await writeClipboardText(Promise.resolve('later'));

        expect(write).toHaveBeenCalledOnce();
        expect(await (await items[0]['text/plain']).text()).toBe('later');
    });

    it('falls back to writeText once the text is there', async () => {
        const writeText = vi.fn(() => Promise.resolve());
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

        await writeClipboardText(Promise.resolve('later'));
        await writeClipboardText('now');

        expect(writeText.mock.calls).toEqual([['later'], ['now']]);
    });
});
