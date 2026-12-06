"use strict";
/**
 * 交互式控制台菜单 (ui/menu.js)
 */

const readline = require("readline");
const { utcToday } = require("../core/accountStore");
const { printMenu } = require("./console");

function ask(rl, prompt, fallback = "") {
  return new Promise((resolve) => {
    rl.question(prompt, (ans) => {
      const val = String(ans || "").trim();
      resolve(val || fallback);
    });
  });
}

async function runInteractiveMenu(runner) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  try {
    while (true) {
      printMenu({
        projectName: runner.projectName,
        domain: runner.domain,
        items: [
          ["1", "日常模式：按 UTC 日切自动跳过今日已完成账号"],
          ["2", "查询模式：刷新积分与主号邀请码"],
          ["3", "拉新模式：生成小号写入 config/invite.txt"],
          ["4", "强制重跑：忽略今日已完成状态全量执行"],
          ["5", "环境体检：检查钱包 / 代理 / 本地打码 / 接码邮箱"],
          ["q", "退出"],
        ],
        dailyTz: runner.tzMode,
        todayStr: utcToday(runner.tzMode),
      });

      const choice = (await ask(rl, "请选择操作 (回车=1): ", "1")).toLowerCase();
      if (choice === "q" || choice === "quit" || choice === "exit") return 0;
      if (choice === "5") {
        await runner.runPreflight();
        continue;
      }
      if (choice === "3") {
        const cntRaw = await ask(rl, "本次生成多少个邀请小号 (回车=1): ", "1");
        await runner.runInvite({ count: parseInt(cntRaw, 10) || 1 });
        continue;
      }
      const rangeSpec = await ask(rl, `账号范围 (回车=全部 ${runner.accounts.length} 个): `, "all");
      const defW = Number(runner.cfg.concurrency?.workers || 5);
      const wRaw = await ask(rl, `并发线程数 (回车=${defW}): `, String(defW));
      await runner.runDaily({
        rangeSpec,
        workers: parseInt(wRaw, 10) || defW,
        force: choice === "4",
        queryOnly: choice === "2",
      });
    }
  } finally {
    rl.close();
  }
}

module.exports = { runInteractiveMenu };
