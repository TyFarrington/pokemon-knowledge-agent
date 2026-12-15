/**
 * Read the embedded textures of a .glb (binary glTF) in the browser: the shiny file for a few
 * Pokémon has the right shiny textures on a broken model, so the viewer paints them onto the
 * regular model instead (see models3d.BROKEN_SHINY in the backend).
 */

const GLB_MAGIC = 0x46546c67; // "glTF"
const JSON_CHUNK = 0x4e4f534a;
const BIN_CHUNK = 0x004e4942;

/** Texture name -> object URL. Call `revoke` when done. */
export async function glbImages(url: string, signal?: AbortSignal) {
  const buffer = await (await fetch(url, { signal })).arrayBuffer();
  const view = new DataView(buffer);
  if (view.getUint32(0, true) !== GLB_MAGIC) throw new Error("Not a .glb file");
  let offset = 12;
  let json: { images?: { name?: string; bufferView?: number; mimeType?: string }[]; bufferViews: { byteOffset?: number; byteLength: number }[] } | null = null;
  let bin = 0;
  while (offset < buffer.byteLength) {
    const length = view.getUint32(offset, true);
    const type = view.getUint32(offset + 4, true);
    if (type === JSON_CHUNK) json = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, offset + 8, length)));
    if (type === BIN_CHUNK) bin = offset + 8;
    offset += 8 + length;
  }
  const images = new Map<string, string>();
  for (const image of json?.images ?? []) {
    if (image.bufferView === undefined || !image.name) continue;
    const view = json!.bufferViews[image.bufferView];
    const start = bin + (view.byteOffset ?? 0);
    const blob = new Blob([buffer.slice(start, start + view.byteLength)], { type: image.mimeType ?? "image/png" });
    images.set(textureKey(image.name), URL.createObjectURL(blob));
  }
  return { images, revoke: () => images.forEach((u) => URL.revokeObjectURL(u)) };
}

/** Match textures across rips by their game part name: "001BodyA1", "pm0001_00_BodyA1" -> "bodya1". */
export const textureKey = (name: string) =>
  (name.toLowerCase().split(/[_|]/).pop() ?? "").replace(/^\d+/, "");

async function loadImage(url: string): Promise<HTMLImageElement> {
  const img = new Image();
  img.crossOrigin = "anonymous";
  img.src = url;
  await img.decode();
  return img;
}

function readPixels(img: HTMLImageElement, width = img.naturalWidth, height = img.naturalHeight) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.drawImage(img, 0, 0, width, height);
  return { canvas, ctx, data: ctx.getImageData(0, 0, width, height) };
}

const quant = (r: number, g: number, b: number) => ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4);

/**
 * Recolour `target` the way `pairs` (same-layout regular -> shiny textures) recolour each other:
 * learn "regular colour -> shiny colour" pixel by pixel, then apply it to the target, keeping each
 * pixel's shading. Colours the pairs never show (an iris, say) are left alone.
 */
export async function transferPalette(pairs: { from: string; to: string }[], target: string): Promise<string> {
  const sums = new Map<number, [number, number, number, number]>(); // key -> r, g, b deltas, count
  for (const pair of pairs) {
    const [from, to] = await Promise.all([loadImage(pair.from), loadImage(pair.to)]);
    const a = readPixels(from, 256, 128).data.data;
    const b = readPixels(to, 256, 128).data.data;
    for (let i = 0; i < a.length; i += 4) {
      if (a[i + 3] < 200 || b[i + 3] < 200) continue;
      const key = quant(a[i], a[i + 1], a[i + 2]);
      const s = sums.get(key) ?? [0, 0, 0, 0];
      s[0] += b[i] - a[i];
      s[1] += b[i + 1] - a[i + 1];
      s[2] += b[i + 2] - a[i + 2];
      s[3] += 1;
      sums.set(key, s);
    }
  }
  const shift = new Map<number, [number, number, number]>();
  sums.forEach(([r, g, b, n], key) => n >= 3 && shift.set(key, [r / n, g / n, b / n]));

  const { canvas, ctx, data } = readPixels(await loadImage(target));
  const px = data.data;
  for (let i = 0; i < px.length; i += 4) {
    if (px[i + 3] < 10) continue;
    const d = shift.get(quant(px[i], px[i + 1], px[i + 2]));
    if (!d) continue;
    px[i] = Math.max(0, Math.min(255, px[i] + d[0]));
    px[i + 1] = Math.max(0, Math.min(255, px[i + 1] + d[1]));
    px[i + 2] = Math.max(0, Math.min(255, px[i + 2] + d[2]));
  }
  ctx.putImageData(data, 0, 0);
  const blob = await new Promise<Blob>((resolve) => canvas.toBlob((b) => resolve(b!), "image/png"));
  return URL.createObjectURL(blob);
}
