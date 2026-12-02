import { Pipe, PipeTransform } from '@angular/core';
import { roleDisplayName } from '@shared/utils';

@Pipe({
    name: 'roleDisplayName',
})
export class RoleDisplayNamePipe implements PipeTransform {
    transform(roleName: string): string {
        return roleDisplayName(roleName);
    }
}
