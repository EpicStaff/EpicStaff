export interface SideSectionNavItem {
    /** Path of the section's route, relative to the route that hosts the menu. */
    route: string;
    label: string;
    /** Sprite icon id for `app-svg-icon` (`#icon-<id>` in `index.html`), e.g. `'settings'`. */
    icon: string;
    /** For an icon drawn edge to edge in its box, which looks larger than the others at the default 1rem. */
    iconSize?: string;
}
