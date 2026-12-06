import { FileAccessDroppedWarning } from '@shared/models';

import { showCopyWarnings } from './copy-warnings.util';

function dropped(path: string): FileAccessDroppedWarning {
    return {
        type: 'file_access_dropped',
        path,
        actions: ['edit'],
        source: 'Parser',
        message: `Dropped edit on '${path}' in 'Parser' — you do not hold it`,
    };
}

describe('showCopyWarnings', () => {
    function shown(warnings: FileAccessDroppedWarning[] | undefined): string[] {
        const toasts: string[] = [];
        showCopyWarnings({ warning: (message: string) => toasts.push(message) }, warnings);
        return toasts;
    }

    it.each([
        { case: 'no warnings field', warnings: undefined, toasts: [] },
        { case: 'an empty list', warnings: [], toasts: [] },
        {
            case: 'one warning',
            warnings: [dropped('a.csv')],
            toasts: [
                "The copy did not keep some file access: Dropped edit on 'a.csv' in 'Parser' — you do not hold it.",
            ],
        },
        {
            case: 'more than three warnings: the first three and a count',
            warnings: ['a.csv', 'b.csv', 'c.csv', 'd.csv', 'e.csv'].map(dropped),
            toasts: [
                "The copy did not keep some file access: Dropped edit on 'a.csv' in 'Parser' — you do not hold it; " +
                    "Dropped edit on 'b.csv' in 'Parser' — you do not hold it; " +
                    "Dropped edit on 'c.csv' in 'Parser' — you do not hold it. … and 2 more.",
            ],
        },
    ])('$case', ({ warnings, toasts }) => {
        expect(shown(warnings)).toEqual(toasts);
    });
});
