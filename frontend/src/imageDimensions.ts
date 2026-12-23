export async function imageDimensions(file: File): Promise<[number, number] | null> {
  const data = new DataView(await file.arrayBuffer());
  const length = data.byteLength;
  if (length >= 24 && data.getUint32(0) === 0x89504e47 && data.getUint32(12) === 0x49484452) {
    return [data.getUint32(16), data.getUint32(20)];
  }
  if (length >= 30 && data.getUint32(0) === 0x52494646 && data.getUint32(8) === 0x57454250) {
    const chunk = data.getUint32(12);
    if (chunk === 0x56503858) {
      const uint24 = (offset: number) => data.getUint16(offset, true) + data.getUint8(offset + 2) * 65536;
      return [uint24(24) + 1, uint24(27) + 1];
    }
    if (chunk === 0x5650384c && data.getUint8(20) === 0x2f) {
      const bits = data.getUint32(21, true);
      return [(bits & 0x3fff) + 1, ((bits >>> 14) & 0x3fff) + 1];
    }
    if (chunk === 0x56503820 && data.getUint16(23) === 0x9d01 && data.getUint8(25) === 0x2a) {
      return [data.getUint16(26, true) & 0x3fff, data.getUint16(28, true) & 0x3fff];
    }
  }
  if (length >= 4 && data.getUint16(0) === 0xffd8) {
    let offset = 2;
    while (offset + 4 <= length && data.getUint8(offset++) === 0xff) {
      while (offset < length && data.getUint8(offset) === 0xff) offset++;
      if (offset + 3 > length) break;
      const marker = data.getUint8(offset++);
      if (marker === 0xda || marker === 0xd9) break;
      const size = data.getUint16(offset);
      if (size < 2 || offset + size > length) break;
      if (size >= 8 && marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
        return [data.getUint16(offset + 5), data.getUint16(offset + 3)];
      }
      offset += size;
    }
  }
  return null;
}
