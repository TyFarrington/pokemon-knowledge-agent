# Draco mesh decoder

Decodes Draco-compressed 3D models (`KHR_draco_mesh_compression`) for `<model-viewer>`, served
from the app itself instead of Google's CDN so the desktop app runs no code fetched at runtime
(`src/lib/model-viewer.ts` points the viewer here).

Copied unchanged from `three@0.183.2`, `examples/jsm/libs/draco/gltf/`. Draco is © Google,
Apache License 2.0: https://github.com/google/draco/blob/main/LICENSE
