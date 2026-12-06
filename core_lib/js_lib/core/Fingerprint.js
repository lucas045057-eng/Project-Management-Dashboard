const crypto = require("crypto");
const settings = require("../config/config");

const FP_VERSION = 2;
const CHROME_RELEASE_DAYS = 28;

const OS_PROFILES = [
  { os: "Windows", weight: 80, uaPlatform: "Windows NT 10.0; Win64; x64", screens: [[1920, 1080, 40], [1366, 768, 12], [1536, 864, 14], [2560, 1440, 10], [1600, 900, 6], [1280, 720, 4]] },
  { os: "macOS", weight: 20, uaPlatform: "Macintosh; Intel Mac OS X 10_15_7", screens: [[1440, 900, 30], [1512, 982, 25], [1728, 1117, 15], [1920, 1080, 15], [2560, 1440, 15]] },
];

const WEBGL_BY_OS = {
  Windows: [
    { vendor: "Google Inc. (Intel)", renderer: "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)" },
    { vendor: "Google Inc. (Intel)", renderer: "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)" },
    { vendor: "Google Inc. (NVIDIA)", renderer: "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)" },
    { vendor: "Google Inc. (NVIDIA)", renderer: "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)" },
    { vendor: "Google Inc. (AMD)", renderer: "ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)" },
  ],
  macOS: [
    { vendor: "Google Inc. (Apple)", renderer: "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)" },
    { vendor: "Google Inc. (Apple)", renderer: "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)" },
    { vendor: "Google Inc. (Apple)", renderer: "ANGLE (Apple, ANGLE Metal Renderer: Apple M3, Unspecified Version)" },
  ],
};

const COUNTRY_LOCALE = {
  VN: "vi-VN", US: "en-US", GB: "en-GB", CA: "en-CA", AU: "en-AU", SG: "en-SG", IN: "en-IN", PH: "en-PH",
  DE: "de-DE", FR: "fr-FR", ES: "es-ES", IT: "it-IT", NL: "nl-NL", PL: "pl-PL", PT: "pt-PT", BR: "pt-BR",
  RU: "ru-RU", UA: "uk-UA", TR: "tr-TR", JP: "ja-JP", KR: "ko-KR", TH: "th-TH", ID: "id-ID", MY: "ms-MY",
  CN: "zh-CN", HK: "zh-HK", TW: "zh-TW", MX: "es-MX", AR: "es-AR",
};

function pickWeighted(items, weightOf) {
  const total = items.reduce((s, it) => s + weightOf(it), 0);
  let r = Math.random() * total;
  for (const it of items) {
    r -= weightOf(it);
    if (r <= 0) return it;
  }
  return items[items.length - 1];
}

function pick(arr) {
  return arr[Math.floor(Math.random() * arr.length)];
}

function randInt(min, max) {
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

function chromeRange() {
  const [min, max] = settings.CHROME_VERSIONS || [136, 142];
  return [Math.min(min, max), Math.max(min, max)];
}

function impitBrowserFor(major) {
  if (major >= 137) return "chrome142";
  if (major >= 132) return "chrome136";
  if (major >= 126) return "chrome131";
  if (major >= 125) return "chrome125";
  return "chrome124";
}

function buildUserAgent(uaPlatform, major) {
  return `Mozilla/5.0 (${uaPlatform}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${major}.0.0.0 Safari/537.36`;
}

function buildAcceptLanguage(locale) {
  const lang = locale.split("-")[0];
  if (locale === "en-US") return "en-US,en;q=0.9";
  if (lang === "en") return `${locale},en-US;q=0.9,en;q=0.8`;
  return `${locale},${lang};q=0.9,en-US;q=0.8,en;q=0.7`;
}

function localTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function generateFingerprint() {
  const profile = pickWeighted(OS_PROFILES, (p) => p.weight);
  const [w, h] = pickWeighted(profile.screens, (s) => s[2]);
  const [minV, maxV] = chromeRange();
  const major = Math.max(minV, maxV - pick([0, 0, 0, 0, 1, 1, 1, 2, 2, 3, 4, 5, 6]));
  const webgl = pick(WEBGL_BY_OS[profile.os]);
  const locale = "en-US";
  const isMac = profile.os === "macOS";

  return {
    fpVersion: FP_VERSION,
    os: profile.os,
    uaPlatform: profile.uaPlatform,
    chromeMajor: major,
    chromeSince: Date.now(),
    userAgent: buildUserAgent(profile.uaPlatform, major),
    impitBrowser: impitBrowserFor(major),
    deviceId: crypto.randomBytes(16).toString("hex"),
    locale,
    language: buildAcceptLanguage(locale),
    timezone: localTimezone(),
    geoLocked: false,
    platform: isMac ? "MacIntel" : "Win32",
    vendor: "Google Inc.",
    deviceCategory: "desktop",
    screen: { width: w, height: h, availWidth: w, availHeight: h - (isMac ? 25 : 40), colorDepth: isMac ? 30 : 24, pixelDepth: isMac ? 30 : 24 },
    viewport: { width: w - randInt(0, 16), height: h - randInt(110, 180) },
    devicePixelRatio: isMac ? 2 : pick([1, 1, 1, 1.25, 1.5]),
    hardwareConcurrency: isMac ? pick([8, 10, 12]) : pick([4, 8, 8, 12, 16]),
    deviceMemory: pick([8, 8, 16]),
    maxTouchPoints: 0,
    webgl,
    canvasHash: crypto.randomBytes(16).toString("hex"),
    audioHash: crypto.randomBytes(16).toString("hex"),
    createdAt: Date.now(),
  };
}

function upgradeFingerprint(fp) {
  let changed = false;
  if (!fp.fpVersion || fp.fpVersion < FP_VERSION) {
    const fresh = generateFingerprint();
    Object.assign(fp, fresh, { deviceId: fp.deviceId || fresh.deviceId, createdAt: fp.createdAt || fresh.createdAt });
    changed = true;
  }

  const [, maxV] = chromeRange();
  const elapsed = Math.floor((Date.now() - (fp.chromeSince || Date.now())) / (CHROME_RELEASE_DAYS * 86400000));
  const target = Math.min(maxV, fp.chromeMajor + Math.max(0, elapsed));
  if (target !== fp.chromeMajor || fp.userAgent !== buildUserAgent(fp.uaPlatform, fp.chromeMajor)) {
    if (target !== fp.chromeMajor) fp.chromeSince = Date.now();
    fp.chromeMajor = target;
    fp.userAgent = buildUserAgent(fp.uaPlatform, target);
    fp.impitBrowser = impitBrowserFor(target);
    changed = true;
  }
  return changed;
}

function applyGeo(fp, geo) {
  if (!geo || fp.geoLocked) return false;
  const countryLocale = COUNTRY_LOCALE[geo.countryCode];
  const locale = countryLocale && Math.random() < 0.7 ? countryLocale : "en-US";
  fp.locale = locale;
  fp.language = buildAcceptLanguage(locale);
  if (geo.timezone) fp.timezone = geo.timezone;
  fp.geoCountry = geo.countryCode || null;
  fp.geoLocked = true;
  return true;
}

module.exports = { generateFingerprint, upgradeFingerprint, applyGeo, impitBrowserFor, buildAcceptLanguage };
