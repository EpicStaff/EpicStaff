import { zipSkippedMessage } from './zip-download.utils';

describe('zipSkippedMessage', () => {
    it.each([
        { case: 'nothing was left out', skipped: { count: 0, names: [] }, message: null },
        {
            case: 'one file was left out',
            skipped: { count: 1, names: ['docs/a.txt'] },
            message: "1 file was left out of the download because you can't export it: docs/a.txt.",
        },
        {
            case: 'every left-out file is named',
            skipped: { count: 2, names: ['docs/a.txt', 'docs/b.txt'] },
            message: "2 files were left out of the download because you can't export them: docs/a.txt, docs/b.txt.",
        },
        {
            case: 'more were left out than are named',
            skipped: { count: 5, names: ['docs/a.txt', 'docs/b.txt', 'docs/c.txt', 'docs/d.txt'] },
            message:
                "5 files were left out of the download because you can't export them: docs/a.txt, docs/b.txt, docs/c.txt and 2 more.",
        },
        {
            case: 'none is named',
            skipped: { count: 4, names: [] },
            message: "4 files were left out of the download because you can't export them.",
        },
    ])('says so when $case', ({ skipped, message }) => {
        expect(zipSkippedMessage(skipped)).toBe(message);
    });
});
