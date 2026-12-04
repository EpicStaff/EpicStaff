/** The name the API and database keep for the built-in role that the UI calls "Editor". */
const BUILT_IN_MEMBER_ROLE_NAME = 'Member';
const BUILT_IN_MEMBER_DISPLAY_NAME = 'Editor';

/**
 * The name the UI shows for a role. The built-in Member role is shown as "Editor"; every other role keeps its name.
 * A custom role named "Editor" (allowed before the backend reserved the name) gets a "(custom)" suffix so it is
 * never mistaken for the built-in role. Display only: never send it back.
 */
export function roleDisplayName(roleName: string): string {
    if (roleName === BUILT_IN_MEMBER_ROLE_NAME) return BUILT_IN_MEMBER_DISPLAY_NAME;
    if (roleName.trim().toLowerCase() === BUILT_IN_MEMBER_DISPLAY_NAME.toLowerCase()) return `${roleName} (custom)`;
    return roleName;
}
