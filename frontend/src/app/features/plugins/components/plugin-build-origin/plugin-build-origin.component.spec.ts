import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PluginBuildOrigin, PluginDeclaredSource } from '../../models/plugin-admin.model';
import { PluginBuildOriginComponent } from './plugin-build-origin.component';

const DEVELOPER_NOTE =
    'The market checked and reviewed the package the developer uploaded; it did not build it from source.';

const DECLARED_SOURCE: PluginDeclaredSource = {
    repository: 'https://git.acme.example/weather',
    commit: '0123456789abcdef0123456789abcdef01234567',
};

describe('PluginBuildOriginComponent', () => {
    let fixture: ComponentFixture<PluginBuildOriginComponent>;
    let element: HTMLElement;

    function render(
        build: PluginBuildOrigin | null | undefined,
        declaredSource: PluginDeclaredSource | null | undefined = null
    ): void {
        fixture.componentRef.setInput('build', build);
        fixture.componentRef.setInput('declaredSource', declaredSource);
        fixture.detectChanges();
    }

    function text(node: Element | null): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function badge(): HTMLElement | null {
        return element.querySelector<HTMLElement>('.plugin-badge');
    }

    function declaredLine(): HTMLElement | null {
        return element.querySelector<HTMLElement>('.build-origin__declared');
    }

    beforeEach(() => {
        TestBed.configureTestingModule({ imports: [PluginBuildOriginComponent] });
        fixture = TestBed.createComponent(PluginBuildOriginComponent);
        element = fixture.nativeElement as HTMLElement;
    });

    it('says the market built it from source, in a neutral tone and without a note', () => {
        render('market');

        expect(text(badge())).toBe('Built by the market from source');
        expect(badge()!.classList).toContain('plugin-badge--neutral');
        expect(text(element)).toBe('Built by the market from source');
    });

    it('warns that the developer built it, and says the market did not build it from source', () => {
        render('developer');

        expect(text(badge())).toBe('Built by the developer');
        expect(badge()!.classList).toContain('plugin-badge--warning');
        expect(text(element)).toBe(`Built by the developer ${DEVELOPER_NOTE}`);
        expect(declaredLine()).toBeNull();
    });

    it('shows the source the developer declares as not verified, linking its repository as market links do', () => {
        render('developer', DECLARED_SOURCE);

        expect(text(declaredLine())).toBe(
            'Declared source: https://git.acme.example/weather · commit 0123456789abcdef0123456789abcdef01234567 ' +
                '— declared by the developer, not verified.'
        );
        const link = declaredLine()!.querySelector('a')!;
        expect(link.getAttribute('href')).toBe('https://git.acme.example/weather');
        expect(link.getAttribute('target')).toBe('_blank');
        expect(link.getAttribute('rel')).toBe('noopener noreferrer nofollow ugc');
    });

    it('shows a declared repository that is not https as text, never as a link or markup', () => {
        render('developer', { repository: 'javascript:alert(1)<b>x</b>', commit: 'abc' });

        expect(text(declaredLine())).toBe(
            'Declared source: javascript:alert(1)<b>x</b> · commit abc — declared by the developer, not verified.'
        );
        expect(declaredLine()!.querySelector('a, b')).toBeNull();
    });

    it('ignores a declared source that comes with a build by the market', () => {
        render('market', DECLARED_SOURCE);

        expect(text(element)).toBe('Built by the market from source');
    });

    it.each<[string, PluginBuildOrigin | null | undefined]>([
        ['an older market that omits it', undefined],
        ['a market that says nothing', null],
    ])('shows nothing for %s, even with a declared source', (_case, build) => {
        render(build, DECLARED_SOURCE);

        expect(element.children).toHaveLength(0);
    });
});
