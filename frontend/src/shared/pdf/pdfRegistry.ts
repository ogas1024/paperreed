interface DestroyablePdf {
  destroy: () => Promise<void> | void;
}

const activePdfs = new Set<DestroyablePdf>();
const activeBlobUrls = new Set<string>();

export function registerPdfDocument(doc: DestroyablePdf): void {
  activePdfs.add(doc);
}

export function unregisterPdfDocument(doc: DestroyablePdf): void {
  activePdfs.delete(doc);
}

export function registerBlobUrl(url: string): void {
  activeBlobUrls.add(url);
}

export function destroyAllPdfResources(): void {
  for (const doc of activePdfs) {
    try {
      void doc.destroy();
    } catch {
      // Ignore cleanup errors during auth reset
    }
  }
  activePdfs.clear();

  if (typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
    for (const url of activeBlobUrls) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // Ignore cleanup errors
      }
    }
  }
  activeBlobUrls.clear();
}
