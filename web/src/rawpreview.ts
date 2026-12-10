// Browsers cannot decode camera raw files (DNG and other TIFF-based formats), but phones store an
// ordinary JPEG preview inside them. This finds those previews; no raw processing happens.

export interface Preview {
  offset: number;
  width: number;
  height: number;
  /** the preview says itself which way up it is */
  oriented: boolean;
}

/** JPEGs a browser can decode that are embedded in the bytes, largest first. */
export function previews(b: Uint8Array): Preview[] {
  const found: Preview[] = [];
  for (let i = b.indexOf(0xff); i >= 0 && i + 4 < b.length; i = b.indexOf(0xff, i + 1)) {
    if (b[i + 1] !== 0xd8 || b[i + 2] !== 0xff) continue;
    let oriented = false;
    for (let p = i + 2; p + 9 < b.length && b[p] === 0xff; ) {
      const marker = b[p + 1];
      if (marker === 0xff) {
        p++;
        continue;
      }
      // baseline, extended and progressive frames; lossless ones (the raw data itself) are not decodable
      if (marker >= 0xc0 && marker <= 0xc2) {
        found.push({ offset: i, height: (b[p + 5] << 8) | b[p + 6], width: (b[p + 7] << 8) | b[p + 8], oriented });
        break;
      }
      if ((marker >= 0xc3 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xcc) || marker === 0xda) break;
      if (marker === 0xe1 && String.fromCharCode(...b.subarray(p + 4, p + 8)) === "Exif") oriented = true;
      p += 2 + ((b[p + 2] << 8) | b[p + 3]);
    }
  }
  return found.sort((x, y) => y.width * y.height - x.width * x.height);
}

/** The EXIF orientation (1 to 8) of a TIFF-based file; 1 when it does not say. */
export function tiffOrientation(b: Uint8Array): number {
  const little = b[0] === 0x49 && b[1] === 0x49;
  if (b.length < 8 || (!little && !(b[0] === 0x4d && b[1] === 0x4d))) return 1;
  const v = new DataView(b.buffer, b.byteOffset, b.byteLength);
  const ifd = v.getUint32(4, little);
  if (ifd + 2 > b.length) return 1;
  const count = v.getUint16(ifd, little);
  for (let i = 0; i < count; i++) {
    const at = ifd + 2 + i * 12;
    if (at + 12 > b.length) break;
    if (v.getUint16(at, little) === 0x0112) {
      const value = v.getUint16(at + 8, little);
      return value >= 1 && value <= 8 ? value : 1;
    }
  }
  return 1;
}

export function isHeif(b: Uint8Array): boolean {
  return /^ftyp(hei|hev|mif1|msf1)/.test(String.fromCharCode(...b.subarray(4, 12)));
}

/** What a file really is, whatever its name says. */
export function describe(b: Uint8Array): string {
  const ascii = (from: number, to: number) => String.fromCharCode(...b.subarray(from, to));
  if (ascii(4, 8) === "ftyp") {
    const brand = ascii(8, 12);
    if (isHeif(b)) return "a HEIC/HEIF picture";
    if (brand.startsWith("avi")) return "an AVIF picture";
    return "a video or other media file";
  }
  if (ascii(0, 4) === "II*\0" || ascii(0, 4) === "MM\0*") return "a TIFF or camera raw file with no usable preview";
  if (b[0] === 0xff && b[1] === 0xd8) return "a JPEG that is damaged or too large for this browser";
  if (ascii(1, 4) === "PNG") return "a PNG that is damaged or too large for this browser";
  return "not a picture format this page knows";
}
