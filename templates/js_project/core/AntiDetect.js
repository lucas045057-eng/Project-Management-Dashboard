const GREASE_CHARS = [" ", "(", ":", "-", ".", "/", ")", ";", "=", "?", "_"];
const GREASE_VERSIONS = ["8", "99", "24"];
const GREASE_ORDERS = [
  [0, 1, 2],
  [0, 2, 1],
  [1, 0, 2],
  [1, 2, 0],
  [2, 0, 1],
  [2, 1, 0],
];

function buildSecChUa(major) {
  const v = Number(major);
  const brands = [`"Not${GREASE_CHARS[v % 11]}A${GREASE_CHARS[(v + 1) % 11]}Brand";v="${GREASE_VERSIONS[v % 3]}"`, `"Chromium";v="${v}"`, `"Google Chrome";v="${v}"`];
  const order = GREASE_ORDERS[v % 6];
  const out = [];
  out[order[0]] = brands[0];
  out[order[1]] = brands[1];
  out[order[2]] = brands[2];
  return out.join(", ");
}

function detectPlatformFromUA(userAgent) {
  if (/iPhone|iPad|iPod/i.test(userAgent)) return "iOS";
  if (/Android/i.test(userAgent)) return "Android";
  if (/Windows/i.test(userAgent)) return "Windows";
  if (/Macintosh|Mac OS X/i.test(userAgent)) return "macOS";
  if (/Linux/i.test(userAgent)) return "Linux";
  return "Windows";
}

function extractChromeVersion(userAgent) {
  const m = userAgent.match(/Chrome\/(\d+)/);
  return m ? m[1] : "142";
}

function buildHeaders(fingerprint, { siteUrl, baseHeaders = {} } = {}) {
  const ua = fingerprint.userAgent;
  const platform = fingerprint.os || detectPlatformFromUA(ua);
  const major = fingerprint.chromeMajor || extractChromeVersion(ua);

  const common = {
    "sec-ch-ua-platform": `"${platform}"`,
    "user-agent": ua,
    accept: "application/json, text/plain, */*",
    "sec-ch-ua": buildSecChUa(major),
    "sec-ch-ua-mobile": "?0",
    "sec-fetch-site": "same-origin",
    "sec-fetch-mode": "cors",
    "sec-fetch-dest": "empty",
    ...(siteUrl ? { referer: `${siteUrl}/` } : {}),
    "accept-language": fingerprint.language || "en-US,en;q=0.9",
    priority: "u=1, i",
    ...baseHeaders,
  };
  const body = {
    "content-type": "application/json",
    ...(siteUrl ? { origin: siteUrl } : {}),
  };
  return { common, body };
}

function buildClientHints(fingerprint) {
  return {
    "x-client-platform": fingerprint.os || detectPlatformFromUA(fingerprint.userAgent),
    "x-client-language": (fingerprint.language || "en-US").split(",")[0],
    "x-client-timezone": fingerprint.timezone,
    "x-client-screen": `${fingerprint.screen.width}x${fingerprint.screen.height}`,
    "x-client-viewport": `${fingerprint.viewport.width}x${fingerprint.viewport.height}`,
    "x-client-dpr": String(fingerprint.devicePixelRatio),
    "x-client-cores": String(fingerprint.hardwareConcurrency),
    "x-client-memory": String(fingerprint.deviceMemory),
  };
}

module.exports = {
  buildHeaders,
  buildClientHints,
  buildSecChUa,
  detectPlatformFromUA,
  extractChromeVersion,
};
