/**
 * 账号范围解析
 *
 * 原来这段逻辑埋在 bot.js 里，只有命令行能用到；现在交互式启动脚本也要用同一套规则，
 * 所以单独抽出来，避免「bat 里校验一套、跑批时另一套」这种对不上的情况。
 *
 * 支持的写法（序号从 1 开始，对应 data/privateKeys.txt 的行序，跳过空行和 # 注释）：
 *   1-50        第 1 到第 50 个
 *   1-3,8,20-25 混着写
 *   20-         第 20 个到最后一个
 *   -50         第 1 到第 50 个
 *   all / *     全部（传空字符串也是全部）
 */

function parseRange(spec, total) {
  const size = Math.max(0, Number(total) || 0);
  const text = String(spec == null ? "" : spec).trim();
  if (!text || /^(all|\*)$/i.test(text)) {
    return Array.from({ length: size }, (_, i) => i + 1);
  }
  const picked = new Set();
  for (const part of text.split(/[,;\s]+/)) {
    const s = part.trim();
    if (!s) continue;
    let m = s.match(/^(\d+)\s*-\s*(\d+)$/);
    if (m) {
      let a = Number(m[1]);
      let b = Number(m[2]);
      if (a > b) [a, b] = [b, a];
      for (let i = a; i <= b; i += 1) picked.add(i);
      continue;
    }
    m = s.match(/^(\d+)\s*-$/);
    if (m) {
      for (let i = Number(m[1]); i <= size; i += 1) picked.add(i);
      continue;
    }
    m = s.match(/^-\s*(\d+)$/);
    if (m) {
      for (let i = 1; i <= Number(m[1]); i += 1) picked.add(i);
      continue;
    }
    if (/^\d+$/.test(s)) picked.add(Number(s));
  }
  return [...picked].filter((n) => n >= 1 && n <= size).sort((a, b) => a - b);
}

// [1,2,3,8,9] -> "1-3,8-9"，只用于展示，避免 500 个序号刷屏
// maxParts <= 0 表示不截断（bat 要拿它当 --range 参数用，截断了就跑错账号）
function formatRange(list, maxParts = 12) {
  const nums = [...list].sort((a, b) => a - b);
  const parts = [];
  let start = null;
  let prev = null;
  for (const n of nums) {
    if (start === null) {
      start = n;
      prev = n;
      continue;
    }
    if (n === prev + 1) {
      prev = n;
      continue;
    }
    parts.push(start === prev ? String(start) : `${start}-${prev}`);
    start = n;
    prev = n;
  }
  if (start !== null) parts.push(start === prev ? String(start) : `${start}-${prev}`);
  if (!parts.length) return "-";
  if (maxParts <= 0 || parts.length <= maxParts) return parts.join(",");
  return `${parts.slice(0, maxParts).join(",")} …（共 ${nums.length} 个）`;
}

module.exports = { parseRange, formatRange };
