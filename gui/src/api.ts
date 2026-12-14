/** 和本地 Python 后端的 JSON 接口。写操作带上自定义请求头（后端用它挡跨站的网页）。 */
import type { Catalog, RunResponse, Spec } from './types';

const H = { 'Content-Type': 'application/json', 'x-socgen': '1' };

async function j<T>(r: Response): Promise<T> {
  const text = await r.text();
  try {
    return JSON.parse(text) as T;
  } catch {
    return { ok: false, msg: text.slice(0, 300) } as unknown as T;
  }
}
const post = <T>(url: string, body: unknown): Promise<T> =>
  fetch(url, { method: 'POST', headers: H, body: JSON.stringify(body) }).then((r) => j<T>(r), (e) => ({ ok: false, msg: String(e) }) as unknown as T);

export const api = {
  catalog: () => fetch('/api/catalog').then((r) => j<{ ok: boolean; catalog: Catalog; msg?: string }>(r)),
  projects: () => fetch('/api/projects').then(
    (r) => j<{ ok: boolean; projects: { name: string; path: string; title: string }[]; path: string | null; msg?: string }>(r)),
  open: (path: string) => post<RunResponse & { path?: string }>('/api/open', { path }),
  run: (stage: 'validate' | 'build' | 'check', body: { data?: Spec; yaml?: string; path?: string | null }) =>
    post<RunResponse>(`/api/${stage}`, body),
  save: (path: string, body: { data?: Spec; yaml?: string }) =>
    post<{ ok: boolean; path?: string; yaml?: string; msg?: string }>('/api/save', { path, ...body }),
  file: (path: string) => fetch(`/api/file?path=${encodeURIComponent(path)}`).then(
    (r) => j<{ ok: boolean; text?: string; msg?: string }>(r)),
};
