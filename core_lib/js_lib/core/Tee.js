// 把控制台输出同时写一份到 logs/ 目录。
//
// 为什么要这个：这个项目的日志原来只打控制台，窗口一关、或者 Ctrl+C 之后
// 往上滚不动，出了问题就没法回溯。加了 tee 之后每次运行都会留一个
// logs/<入口>-YYYYMMDD-HHMMSS.log，带时间戳，事后可以直接翻。
//
// 只做「复制」，不改任何原有输出行为；写日志失败一律静默，绝不影响主流程。

const fs = require("fs");
const path = require("path");

const ANSI = /\x1b\[[0-9;]*[a-zA-Z]/g;
const KEEP_FILES = 20;
let installed = false;

function pad(n) {
  return String(n).padStart(2, "0");
}

function prune(dir) {
  try {
    const files = fs
      .readdirSync(dir)
      .filter((f) => /\.log$/i.test(f))
      .map((f) => ({ f, t: fs.statSync(path.join(dir, f)).mtimeMs }))
      .sort((a, b) => b.t - a.t);
    for (const { f } of files.slice(KEEP_FILES)) fs.unlinkSync(path.join(dir, f));
  } catch {}
}

function installTee({ dir, prefix } = {}) {
  if (installed) return null;
  installed = true;
  try {
    const logDir = dir || path.join(__dirname, "..", "logs");
    const name = prefix || path.basename(process.argv[1] || "run", ".js") || "run";
    fs.mkdirSync(logDir, { recursive: true });
    const d = new Date();
    const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
    const file = path.join(logDir, `${name}-${stamp}.log`);
    const stream = fs.createWriteStream(file, { flags: "a" });

    stream.write(`# ${name} 启动于 ${d.toLocaleString()}\n# 命令行：${process.argv.join(" ")}\n\n`);

    const wrap = (orig) =>
      function (chunk, enc, cb) {
        try {
          const text = Buffer.isBuffer(chunk) ? chunk.toString("utf8") : String(chunk);
          stream.write(text.replace(ANSI, ""));
        } catch {}
        return orig.call(this, chunk, enc, cb);
      };

    process.stdout.write = wrap(process.stdout.write);
    process.stderr.write = wrap(process.stderr.write);

    // 退出时补一行。被强杀（SIGKILL / 关窗口）时这行不会出现，
    // 反过来也能用来判断「是正常结束还是被杀」。
    process.on("exit", (code) => {
      try {
        stream.write(`\n# 进程退出 code=${code} @ ${new Date().toLocaleString()}\n`);
        stream.end();
      } catch {}
    });

    prune(logDir);
    return file;
  } catch {
    return null;
  }
}

module.exports = { installTee };
