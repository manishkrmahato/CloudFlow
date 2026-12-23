import { useEffect, useState } from "react";

export const operations = {
  smart_fit: "Smart Fit", smart_compress: "Smart Compress", creator_studio: "Creator Studio",
  workflow: "Workflow Builder", resize: "Resize", compress: "Compress", grayscale: "Grayscale",
  jpeg_to_png: "JPEG to PNG", png_to_jpeg: "PNG to JPEG",
} as const;
export type Tool = keyof typeof operations;
export type Status = "QUEUED" | "PROCESSING" | "COMPLETED" | "FAILED";
export type Job = {
  id: string; filename: string; operation: Tool; status: Status; attempt_count: number;
  error_message: string | null; created_at: string; started_at: string | null; completed_at: string | null;
  preset_label: string | null; cache_hit: boolean;
  result_metadata: { bytes: number; format: string; width: number; height: number; quality: number | null } | null;
};
export type User = { id: string; email: string; is_admin: boolean };
export type Api = <T>(path: string, init?: RequestInit) => Promise<{ data: T; headers: Headers }>;
export const isActive = (job: Job) => job.status === "QUEUED" || job.status === "PROCESSING";

export class RequestError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Something went wrong. Try again.";

export async function request<T>(path: string, init: RequestInit = {}, token?: string) {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", "Bearer " + token);
  let response: Response;
  try {
    response = await fetch("/api/v1" + path, { ...init, headers });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new RequestError(0, "Could not reach CloudFlow. Check your connection and try again.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map((item) => item.msg).join(". ") : "The request could not be completed.";
    throw new RequestError(response.status, response.status === 429 && !path.startsWith("/auth/")
      ? message + ". Wait for jobs to finish or try again when your quota resets."
      : message);
  }
  try {
    return { data: await response.json() as T, headers: response.headers };
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new RequestError(0, "CloudFlow returned an unreadable response. Try again in a moment.");
  }
}

export function useResource<T>(
  api: Api, path: string | null, interval = 0, revision = 0, shouldPoll?: (data: T) => boolean,
) {
  const [snapshot, setSnapshot] = useState<{ path: string; data: T; headers: Headers }>();
  const [failure, setFailure] = useState<{ path: string; message: string }>();
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let pending = false;
    let current: T | undefined;
    async function load() {
      if (pending || !path || controller.signal.aborted) return;
      pending = true;
      try {
        const response = await api<T>(path, { signal: controller.signal });
        if (!controller.signal.aborted) {
          current = response.data;
          setSnapshot({ path, ...response });
          setFailure(undefined);
        }
      } catch (error) {
        if (!controller.signal.aborted) setFailure({ path, message: errorMessage(error) });
      } finally {
        pending = false;
      }
    }
    void load();
    const poll = () => { if (!document.hidden && (!shouldPoll || current === undefined || shouldPoll(current))) void load(); };
    const timer = interval ? window.setInterval(poll, interval) : undefined;
    if (interval) document.addEventListener("visibilitychange", poll);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [api, path, interval, revision, refresh, shouldPoll]);

  return {
    data: snapshot?.path === path ? snapshot?.data : undefined,
    headers: snapshot?.path === path ? snapshot?.headers : undefined,
    error: failure?.path === path ? failure?.message : undefined,
    reload: () => setRefresh((value) => value + 1),
  };
}

export function formatBytes(bytes: number) {
  if (bytes < 1024) return bytes + " B";
  return bytes < 1024 ** 2 ? (bytes / 1024).toFixed(1) + " KiB" : (bytes / 1024 ** 2).toFixed(1) + " MiB";
}
