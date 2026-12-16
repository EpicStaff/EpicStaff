import { GetMcpToolRequest, GetPythonCodeToolRequest } from '@shared/models';
import { Observable } from 'rxjs';

export interface ToolsSource {
    getPythonCodeTools(): Observable<GetPythonCodeToolRequest[]>;
    getMcpTools(): Observable<GetMcpToolRequest[]>;
}
