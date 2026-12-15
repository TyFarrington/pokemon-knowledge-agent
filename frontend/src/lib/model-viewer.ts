/**
 * Load the <model-viewer> element once, client side. It lowers its render resolution whenever
 * the frame rate dips (several animated models on a page), which makes models blurry and
 * jittery; keep it at full resolution instead. Its Draco decoder is served from public/draco/,
 * not Google's CDN, so the desktop app never runs code fetched at runtime.
 */
let loading: Promise<void> | null = null;

type ViewerConfig = { ModelViewerElement?: Record<string, unknown> };

export function loadModelViewer(): Promise<void> {
  loading ??= (() => {
    const draco = new URL("/draco/", window.location.origin).href;
    // Every <model-viewer> re-reads this global when it's created and falls back to the CDN, so
    // set it before the library loads (model-viewer's documented configuration object).
    const global = self as unknown as ViewerConfig;
    global.ModelViewerElement = { ...global.ModelViewerElement, dracoDecoderLocation: draco };
    return import("@google/model-viewer").then(({ ModelViewerElement }) => {
      ModelViewerElement.minimumRenderScale = 1;
      ModelViewerElement.dracoDecoderLocation = draco;
    });
  })();
  return loading;
}
