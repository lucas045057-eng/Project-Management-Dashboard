const settings = require("../config/config");

const sleepMs = (ms) => new Promise((r) => setTimeout(r, Math.max(0, ms)));

function randBetween(min, max) {
  return min + Math.random() * (max - min);
}

function gauss() {
  let u = 0;
  let v = 0;
  while (!u) u = Math.random();
  while (!v) v = Math.random();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
}

function humanDelaySec([min, max] = [1, 5], { longPause = true } = {}) {
  const lo = Math.min(min, max);
  const hi = Math.max(min, max);
  let s = lo + (hi - lo) * 0.4 + gauss() * ((hi - lo) / 4);
  s = Math.min(hi, Math.max(lo, s));
  if (longPause && Math.random() < (settings.LONG_PAUSE_CHANCE ?? 0.08)) s += randBetween(hi, hi * 3);
  return s;
}

async function think(range = settings.DELAY_BETWEEN_REQUESTS, opts) {
  const s = humanDelaySec(range, opts);
  await sleepMs(s * 1000);
  return s;
}

async function microJitter() {
  const [min, max] = settings.REQUEST_JITTER_MS || [150, 900];
  await sleepMs(randBetween(min, max));
}

function jitter(value, pct = 0.2) {
  return value * (1 + randBetween(-pct, pct));
}

function shuffle(arr) {
  const a = [...arr];
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

module.exports = { sleepMs, randBetween, humanDelaySec, think, microJitter, jitter, shuffle };
