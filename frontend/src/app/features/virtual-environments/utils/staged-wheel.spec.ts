import { detectedLibraryName, diagnoseStagedWheels, MAX_WHEEL_FILE_BYTES, StagedWheelIssue } from './staged-wheel';

/** A chosen file of a given name, and of a size only the size check ever looks at. */
function chosen(name: string, size = 1_024): File {
    const file = new File(['payload'], name);
    Object.defineProperty(file, 'size', { value: size });
    return file;
}

function issues(files: File[], options?: Parameters<typeof diagnoseStagedWheels>[1]): (StagedWheelIssue | null)[] {
    return diagnoseStagedWheels(files, options).map((wheel) => wheel.issue);
}

describe('diagnoseStagedWheels', () => {
    it('reads the distribution and version off wheel names and accepts source archives as they are', () => {
        const staged = diagnoseStagedWheels([
            chosen('setup.exe'),
            chosen('Print_Hello_World-0.3.0-1-py3-none-any.whl'),
            chosen('print_hello_world-0.4.0-py3-none-any.whl'),
            chosen('whatever.zip'),
        ]);

        expect(staged.map(({ distribution, version, issue }) => ({ distribution, version, issue }))).toEqual([
            { distribution: null, version: null, issue: 'unsupported-file' },
            { distribution: 'print-hello-world', version: '0.3.0', issue: null },
            { distribution: 'print-hello-world', version: '0.4.0', issue: null },
            { distribution: null, version: null, issue: null },
        ]);
        // A refused file names nothing, so the first readable wheel names the library.
        expect(detectedLibraryName(staged)).toBe('print-hello-world');
        expect(detectedLibraryName(diagnoseStagedWheels([chosen('lib_pyproject.tar.gz')]))).toBeNull();
    });

    it('refuses files that cannot join the library', () => {
        const wheel = 'print_hello_world-0.3.0-py3-none-any.whl';

        expect(
            issues([
                chosen(wheel),
                chosen('requests-2.32.3-py3-none-any.whl'),
                chosen(wheel),
                chosen('print_hello_world-latest-py3-none-any.whl'),
                chosen('print_hello_world-0.5.0-py3-none-any.whl', MAX_WHEEL_FILE_BYTES + 1),
            ])
        ).toEqual([null, 'other-library', 'duplicate-version', 'unreadable-name', 'too-large']);
        expect(
            issues([chosen(wheel), chosen('print_hello_world-0.4.0-py3-none-any.whl', MAX_WHEEL_FILE_BYTES)], {
                libraryName: 'Print_Hello_World',
                storedVersions: ['0.3.0'],
            })
        ).toEqual(['duplicate-version', null]);
    });

    it.each([
        ['zope.interface-6.0-py3-none-any.whl', 'zope-interface', '6.0'],
        ['requests-2.32.3-py3-none-any.whl', 'requests', '2.32.3'],
    ])('reads %s as %s %s', (filename, distribution, version) => {
        expect(diagnoseStagedWheels([chosen(filename)])[0]).toMatchObject({ distribution, version, issue: null });
    });

    it.each([['print_hello_world.whl'], ['print_hello_world-py3-none-any.whl']])(
        'refuses %s as unreadable',
        (filename) => {
            expect(issues([chosen(filename)])).toEqual(['unreadable-name']);
        }
    );

    it.each([
        // An archive's name says nothing reliable; its build decides what it holds.
        ['requests-2.32.3.tar.gz', null],
        ['requests-2.32.3-py3-none-any.whl', 'other-library'],
    ])('holds %s to an existing library named print-hello-world: %s', (filename, issue) => {
        expect(issues([chosen(filename)], { libraryName: 'print-hello-world' })).toEqual([issue]);
    });
});
