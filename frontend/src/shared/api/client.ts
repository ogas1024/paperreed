import createClient, { type Middleware } from "openapi-fetch";
import { getCsrfToken } from "./csrf";
import type { components, paths } from "./generated/schema";

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

const csrfMiddleware: Middleware = {
  async onRequest({ request }) {
    if (UNSAFE_METHODS.has(request.method.toUpperCase())) {
      const token = getCsrfToken();
      if (token && !request.headers.has("X-CSRF-Token")) {
        request.headers.set("X-CSRF-Token", token);
      }
    }
    return request;
  },
};

export const apiClient = createClient<paths>({
  baseUrl: "",
  credentials: "include",
});

apiClient.use(csrfMiddleware);

export type ImportBatchResponse = components["schemas"]["ImportBatchResponse"];
export type DocumentDTO = components["schemas"]["DocumentDTO"];

export async function uploadPdfBatch(
  files: File[],
  idempotencyKey?: string,
): Promise<ImportBatchResponse> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file);
  }
  const headers = new Headers();
  const csrf = getCsrfToken();
  if (csrf) {
    headers.set("X-CSRF-Token", csrf);
  }
  if (idempotencyKey) {
    headers.set("Idempotency-Key", idempotencyKey);
  }
  const resp = await fetch("/api/v1/imports/upload", {
    method: "POST",
    credentials: "include",
    headers,
    body: form,
  });
  if (!resp.ok) {
    const errBody = (await resp.json().catch(() => null)) as { message?: string } | null;
    throw new Error(errBody?.message ?? `Upload failed (HTTP ${resp.status})`);
  }
  return (await resp.json()) as ImportBatchResponse;
}

export async function attachDocumentPdf(docId: string, file: File): Promise<DocumentDTO> {
  const form = new FormData();
  form.append("file", file);
  const headers = new Headers();
  const csrf = getCsrfToken();
  if (csrf) {
    headers.set("X-CSRF-Token", csrf);
  }
  const resp = await fetch(`/api/v1/documents/${encodeURIComponent(docId)}/pdf`, {
    method: "POST",
    credentials: "include",
    headers,
    body: form,
  });
  if (!resp.ok) {
    const errBody = (await resp.json().catch(() => null)) as { message?: string } | null;
    throw new Error(errBody?.message ?? `Attach PDF failed (HTTP ${resp.status})`);
  }
  return (await resp.json()) as DocumentDTO;
}
