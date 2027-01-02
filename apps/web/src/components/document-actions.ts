"use client";

import { useState } from "react";

import { apiErrorOf } from "@/lib/api";
import {
  getDownloadUrl,
  type DownloadDisposition,
} from "@/lib/documents";

export function useOriginalFile(
  projectId: string,
  revisionId: string,
  revisionDocumentId: string,
  onStateChanged?: (message: string) => void,
) {
  const [busy, setBusy] = useState<DownloadDisposition | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(disposition: DownloadDisposition) {
    setError(null);
    setBusy(disposition);
    const tab = disposition === "inline" ? window.open("", "_blank") : null;
    try {
      const { url } = await getDownloadUrl(
        projectId,
        revisionId,
        revisionDocumentId,
        disposition,
      );
      if (disposition === "inline") {
        if (tab) {
          tab.opener = null;
          tab.location.href = url;
        } else {
          window.open(url, "_blank", "noopener");
        }
      } else {
        window.location.assign(url);
      }
    } catch (err) {
      tab?.close();
      const { status, detail } = apiErrorOf(err);
      setError(detail);
      if (status === 404 || status === 409) {
        onStateChanged?.(detail);
      }
    } finally {
      setBusy(null);
    }
  }

  return { busy, error, run };
}
