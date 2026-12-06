const crypto = require("crypto");

const MASK64 = (1n << 64n) - 1n;
const IV = [
  0x6a09e667f3bcc908n, 0xbb67ae8584caa73bn, 0x3c6ef372fe94f82bn, 0xa54ff53a5f1d36f1n,
  0x510e527fade682d1n, 0x9b05688c2b3e6c1fn, 0x1f83d9abfb41bd6bn, 0x5be0cd19137e2179n,
];
const SIGMA = [
  [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
  [14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3],
  [11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4],
  [7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8],
  [9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13],
  [2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9],
  [12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11],
  [13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10],
  [6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5],
  [10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0],
];
const rotr = (x, n) => ((x >> n) | (x << (64n - n))) & MASK64;

function blake2b(data, outLen) {
  const h = IV.slice();
  h[0] ^= 0x01010000n ^ BigInt(outLen);
  const blocks = Math.max(1, Math.ceil(data.length / 128));
  for (let b = 0; b < blocks; b++) {
    const chunk = Buffer.alloc(128);
    data.copy(chunk, 0, b * 128, Math.min(data.length, (b + 1) * 128));
    const m = Array.from({ length: 16 }, (_, i) => chunk.readBigUInt64LE(i * 8));
    const last = b === blocks - 1;
    const t = BigInt(last ? data.length : (b + 1) * 128);
    const v = [...h, ...IV];
    v[12] ^= t & MASK64;
    v[13] ^= t >> 64n;
    if (last) v[14] ^= MASK64;
    const G = (a, bb, c, d, x, y) => {
      v[a] = (v[a] + v[bb] + x) & MASK64;
      v[d] = rotr(v[d] ^ v[a], 32n);
      v[c] = (v[c] + v[d]) & MASK64;
      v[bb] = rotr(v[bb] ^ v[c], 24n);
      v[a] = (v[a] + v[bb] + y) & MASK64;
      v[d] = rotr(v[d] ^ v[a], 16n);
      v[c] = (v[c] + v[d]) & MASK64;
      v[bb] = rotr(v[bb] ^ v[c], 63n);
    };
    for (let r = 0; r < 12; r++) {
      const s = SIGMA[r % 10];
      G(0, 4, 8, 12, m[s[0]], m[s[1]]);
      G(1, 5, 9, 13, m[s[2]], m[s[3]]);
      G(2, 6, 10, 14, m[s[4]], m[s[5]]);
      G(3, 7, 11, 15, m[s[6]], m[s[7]]);
      G(0, 5, 10, 15, m[s[8]], m[s[9]]);
      G(1, 6, 11, 12, m[s[10]], m[s[11]]);
      G(2, 7, 8, 13, m[s[12]], m[s[13]]);
      G(3, 4, 9, 14, m[s[14]], m[s[15]]);
    }
    for (let i = 0; i < 8; i++) h[i] ^= v[i] ^ v[i + 8];
  }
  const out = Buffer.alloc(64);
  h.forEach((x, i) => out.writeBigUInt64LE(x, i * 8));
  return out.subarray(0, outLen);
}

const b2b512 = (...parts) => {
  const hs = crypto.createHash("blake2b512");
  for (const p of parts) hs.update(p);
  return hs.digest();
};
const le32 = (n) => {
  const b = Buffer.alloc(4);
  b.writeUInt32LE(n >>> 0);
  return b;
};

function hPrime(outLen, ...parts) {
  const input = Buffer.concat([le32(outLen), ...parts]);
  if (outLen <= 64) return outLen === 64 ? b2b512(input) : blake2b(input, outLen);
  const r = Math.ceil(outLen / 32) - 2;
  const out = Buffer.alloc(outLen);
  let v = b2b512(input);
  v.copy(out, 0, 0, 32);
  for (let i = 1; i < r; i++) {
    v = b2b512(v);
    v.copy(out, i * 32, 0, 32);
  }
  const lastLen = outLen - 32 * r;
  (lastLen === 64 ? b2b512(v) : blake2b(v, lastLen)).copy(out, r * 32);
  return out;
}


function GB(v, a, b, c, d) {
  let al = v[a], ah = v[a + 1], bl = v[b], bh = v[b + 1], cl = v[c], ch = v[c + 1], dl = v[d], dh = v[d + 1];
  let xl, xh, ll, lh, hl, mid, pl, ph, s;

  xl = al & 0xffff; xh = al >>> 16; ll = xl * (bl & 0xffff); lh = xl * (bl >>> 16); hl = xh * (bl & 0xffff);
  mid = (ll >>> 16) + (lh & 0xffff) + (hl & 0xffff);
  pl = ((mid << 16) | (ll & 0xffff)) >>> 0; ph = (xh * (bl >>> 16) + (lh >>> 16) + (hl >>> 16) + (mid >>> 16)) >>> 0;
  ph = ((ph << 1) | (pl >>> 31)) >>> 0; pl = (pl << 1) >>> 0;
  s = al + bl + pl; ah = (ah + bh + ph + ((s / 4294967296) | 0)) >>> 0; al = s >>> 0;
  xl = (dl ^ al) >>> 0; dl = (dh ^ ah) >>> 0; dh = xl;
  xl = cl & 0xffff; xh = cl >>> 16; ll = xl * (dl & 0xffff); lh = xl * (dl >>> 16); hl = xh * (dl & 0xffff);
  mid = (ll >>> 16) + (lh & 0xffff) + (hl & 0xffff);
  pl = ((mid << 16) | (ll & 0xffff)) >>> 0; ph = (xh * (dl >>> 16) + (lh >>> 16) + (hl >>> 16) + (mid >>> 16)) >>> 0;
  ph = ((ph << 1) | (pl >>> 31)) >>> 0; pl = (pl << 1) >>> 0;
  s = cl + dl + pl; ch = (ch + dh + ph + ((s / 4294967296) | 0)) >>> 0; cl = s >>> 0;
  xl = bl ^ cl; xh = bh ^ ch; bl = ((xl >>> 24) | (xh << 8)) >>> 0; bh = ((xh >>> 24) | (xl << 8)) >>> 0;
  xl = al & 0xffff; xh = al >>> 16; ll = xl * (bl & 0xffff); lh = xl * (bl >>> 16); hl = xh * (bl & 0xffff);
  mid = (ll >>> 16) + (lh & 0xffff) + (hl & 0xffff);
  pl = ((mid << 16) | (ll & 0xffff)) >>> 0; ph = (xh * (bl >>> 16) + (lh >>> 16) + (hl >>> 16) + (mid >>> 16)) >>> 0;
  ph = ((ph << 1) | (pl >>> 31)) >>> 0; pl = (pl << 1) >>> 0;
  s = al + bl + pl; ah = (ah + bh + ph + ((s / 4294967296) | 0)) >>> 0; al = s >>> 0;
  xl = dl ^ al; xh = dh ^ ah; dl = ((xl >>> 16) | (xh << 16)) >>> 0; dh = ((xh >>> 16) | (xl << 16)) >>> 0;
  xl = cl & 0xffff; xh = cl >>> 16; ll = xl * (dl & 0xffff); lh = xl * (dl >>> 16); hl = xh * (dl & 0xffff);
  mid = (ll >>> 16) + (lh & 0xffff) + (hl & 0xffff);
  pl = ((mid << 16) | (ll & 0xffff)) >>> 0; ph = (xh * (dl >>> 16) + (lh >>> 16) + (hl >>> 16) + (mid >>> 16)) >>> 0;
  ph = ((ph << 1) | (pl >>> 31)) >>> 0; pl = (pl << 1) >>> 0;
  s = cl + dl + pl; ch = (ch + dh + ph + ((s / 4294967296) | 0)) >>> 0; cl = s >>> 0;
  xl = bl ^ cl; xh = bh ^ ch; bl = ((xl << 1) | (xh >>> 31)) >>> 0; bh = ((xh << 1) | (xl >>> 31)) >>> 0;

  v[a] = al; v[a + 1] = ah; v[b] = bl; v[b + 1] = bh; v[c] = cl; v[c + 1] = ch; v[d] = dl; v[d + 1] = dh;
}

const G_ORDER = [0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15, 0, 5, 10, 15, 1, 6, 11, 12, 2, 7, 8, 13, 3, 4, 9, 14];
const G_IDX = (() => {
  const words = [];
  for (let i = 0; i < 8; i++) words.push(Array.from({ length: 16 }, (_, j) => 16 * i + j));
  for (let i = 0; i < 8; i++) {
    const w = [];
    for (let k = 0; k < 8; k++) w.push(2 * i + 16 * k, 2 * i + 16 * k + 1);
    words.push(w);
  }
  const out = new Uint16Array(16 * G_ORDER.length);
  let k = 0;
  for (const w of words) for (const g of G_ORDER) out[k++] = w[g] * 2;
  return out;
})();

const R = new Uint32Array(256);
const T = new Uint32Array(256);
function fillBlock(mem, prev, ref, next, withXor) {
  const p = prev * 256, r = ref * 256, n = next * 256;
  for (let i = 0; i < 256; i++) {
    const x = (mem[p + i] ^ mem[r + i]) >>> 0;
    R[i] = x;
    T[i] = withXor ? x ^ mem[n + i] : x;
  }
  for (let i = 0; i < G_IDX.length; i += 4) GB(R, G_IDX[i], G_IDX[i + 1], G_IDX[i + 2], G_IDX[i + 3]);
  for (let i = 0; i < 256; i++) mem[n + i] = T[i] ^ R[i];
}

function mulHi32(x, y) {
  const a = (x >>> 16) * y;
  const b = (x & 0xffff) * y;
  return Math.floor(a / 65536) + Math.floor(((a % 65536) * 65536 + b) / 4294967296);
}

let memCache = null;

function argon2(o) {
  const { password, salt, type = 0, version = 0x13, passes, memory, parallelism = 1, tagLength } = o;
  if (parallelism !== 1) throw new Error("argon2: only parallelism=1 supported");
  const H0 = b2b512(
    le32(parallelism), le32(tagLength), le32(memory), le32(passes), le32(version), le32(type),
    le32(password.length), password, le32(salt.length), salt, le32(0), le32(0),
  );
  const laneLength = 4 * Math.floor(memory / 4);
  const segLength = laneLength / 4;
  const words = laneLength * 256;
  if (!memCache || memCache.length !== words) memCache = new Uint32Array(words);
  const mem = memCache;

  for (let i = 0; i < 2; i++) {
    const blk = hPrime(1024, H0, le32(i), le32(0));
    for (let k = 0; k < 256; k++) mem[i * 256 + k] = blk.readUInt32LE(k * 4);
  }

  for (let pass = 0; pass < passes; pass++) {
    for (let slice = 0; slice < 4; slice++) {
      for (let index = pass === 0 && slice === 0 ? 2 : 0; index < segLength; index++) {
        const curr = slice * segLength + index;
        const prev = curr === 0 ? laneLength - 1 : curr - 1;
        if (type !== 0) throw new Error("argon2: only argon2d (t=0) supported");
        const J1 = mem[prev * 256];
        let area;
        if (pass === 0) area = slice === 0 ? index - 1 : slice * segLength + index - 1;
        else area = laneLength - segLength + index - 1;
        let rel = mulHi32(J1, J1);
        rel = area - 1 - mulHi32(area, rel);
        const start = pass !== 0 && slice !== 3 ? (slice + 1) * segLength : 0;
        const ref = (start + rel) % laneLength;
        fillBlock(mem, prev, ref, curr, version !== 0x10 && pass !== 0);
      }
    }
  }

  const last = Buffer.alloc(1024);
  for (let k = 0; k < 256; k++) last.writeUInt32LE(mem[(laneLength - 1) * 256 + k], k * 4);
  return hPrime(tagLength, last);
}

module.exports = { argon2, blake2b, hPrime };
