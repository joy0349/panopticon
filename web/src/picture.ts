// Gets a chosen file ready for face search, in the browser wherever it can read the file.
import { describe, isHeif, previews, tiffOrientation } from "./rawpreview";

/** Turns a file this browser cannot read into a JPEG it can. */
export type Convert = (file: Blob) => Promise<Blob>;

const LONG_EDGE = 1600;

// EXIF orientation -> canvas transform, for a w x h picture drawn at the origin
const TURNS: Record<number, (w: number, h: number) => [number, number, number, number, number, number]> = {
  2: (w) => [-1, 0, 0, 1, w, 0],
  3: (w, h) => [-1, 0, 0, -1, w, h],
  4: (_, h) => [1, 0, 0, -1, 0, h],
  5: () => [0, 1, 1, 0, 0, 0],
  6: (_, h) => [0, 1, -1, 0, h, 0],
  7: (w, h) => [0, -1, -1, 0, h, w],
  8: (w) => [0, -1, 1, 0, 0, w],
};

/** The file as a bitmap; for camera raw files, the JPEG preview stored inside; HEIC is converted by the portal. */
async function decode(file: File, convert: Convert): Promise<{ bitmap: ImageBitmap; turn: number }> {
  const upright: ImageBitmapOptions = { imageOrientation: "from-image" };
  try {
    return { bitmap: await createImageBitmap(file, upright), turn: 1 };
  } catch {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (isHeif(bytes)) return { bitmap: await createImageBitmap(await convert(file), upright), turn: 1 };
    const tiff = tiffOrientation(bytes);
    for (const p of previews(bytes).slice(0, 4)) {
      if (Math.max(p.width, p.height) < 320) break; // thumbnails are too small to find faces in
      try {
        const bitmap = await createImageBitmap(file.slice(p.offset, file.size, "image/jpeg"), upright);
        return { bitmap, turn: p.oriented ? 1 : tiff };
      } catch {
        /* try the next one */
      }
    }
    throw new Error(`This browser cannot read that file: it is ${describe(bytes)}. Try a JPEG or PNG.`);
  }
}

// re-drawn in the browser: upright, smaller, and without the file's location or camera details
export async function prepare(file: File, convert: Convert): Promise<Blob> {
  const { bitmap, turn } = await decode(file, convert);
  const scale = Math.min(1, LONG_EDGE / Math.max(bitmap.width, bitmap.height));
  const w = Math.round(bitmap.width * scale);
  const h = Math.round(bitmap.height * scale);
  const canvas = document.createElement("canvas");
  [canvas.width, canvas.height] = turn >= 5 ? [h, w] : [w, h];
  const ctx = canvas.getContext("2d")!;
  if (TURNS[turn]) ctx.setTransform(...TURNS[turn](w, h));
  ctx.drawImage(bitmap, 0, 0, w, h);
  bitmap.close();
  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("could not read the picture"))), "image/jpeg", 0.92),
  );
}
