# -*- coding: utf-8 -*-
"""独立脚本代理池 (proxy_pool/sync_pool.py) 核心逻辑单元测试。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

FACTORY_DIR = Path(__file__).resolve().parent.parent
if str(FACTORY_DIR) not in sys.path:
    sys.path.insert(0, str(FACTORY_DIR))

from proxy_pool import sync_pool  # noqa: E402
from proxy_pool.sync_pool import CLI_GROUP_FALLBACK, build_pool_config, validate_mihomo_config  # noqa: E402


class TestProxyPoolBuilder(unittest.TestCase):
    def test_build_pool_config_isolates_tun_and_preserves_ns_policy(self) -> None:
        sample_doc = {
            "dns": {
                "nameserver-policy": {
                    "c.normal.main.sys-metric-report.com": ["https://110.42.61.167:1000/q-query"],
                    "rule-set:category-ads-all,awavenue-ads": "rcode://success",
                    "rule-set:cn": ["223.5.5.5"],
                    "geosite:cn": ["119.29.29.29"],
                },
                "nameserver": ["https://dns.alidns.com/dns-query", "https://custom.example.org/dns-query"],
            },
            "proxies": [
                {"name": "剩余流量：100GB", "type": "ss", "server": "info.example.com", "port": 443},
                {"name": "香港01", "type": "ss", "server": "hk.example.com", "port": 443},
                {"name": "日本01", "type": "ss", "server": "jp.example.com", "port": 443},
                {"name": "美国01", "type": "ss", "server": "us.example.com", "port": 443},
                {"name": "俄罗斯01", "type": "ss", "server": "ru.example.com", "port": 443},
            ],
        }
        cfg = {
            "port_start": 7000,
            "port_end": 7195,
            "controller": "127.0.0.1:19097",
            "tunnels": [
                {"name": "resi-us-3010", "listen_port": 23010, "target": "us.example-resi.com:3010"},
                {"name": "resi-sg-3010", "listen_port": 23011, "target": "sg.example-resi.com:3010"},
            ],
        }
        mihomo_cfg, entries = build_pool_config([({"name": "b", "prefix": "B | "}, sample_doc)], cfg)

        # 绝不启用 TUN、绝不监听系统混合端口或 DNS 端口
        self.assertEqual(mihomo_cfg["tun"], {"enable": False})
        self.assertNotIn("mixed-port", mihomo_cfg)
        self.assertNotIn("listen", mihomo_cfg["dns"])
        self.assertEqual(mihomo_cfg["dns"]["enhanced-mode"], "redir-host")
        self.assertIn("c.normal.main.sys-metric-report.com", mihomo_cfg["dns"]["nameserver-policy"])
        self.assertNotIn("rule-set:category-ads-all,awavenue-ads", mihomo_cfg["dns"]["nameserver-policy"])
        self.assertNotIn("rule-set:cn", mihomo_cfg["dns"]["nameserver-policy"])
        self.assertNotIn("geosite:cn", mihomo_cfg["dns"]["nameserver-policy"])

        # 提示节点和俄罗斯节点已过滤，保留 HK/JP/US 3 个有效节点
        self.assertEqual(len(entries), 3)
        self.assertEqual([e["port"] for e in entries], [7000, 7001, 7002])

        # CLI 故障转移组排除香港节点
        cli_group = next(g for g in mihomo_cfg["proxy-groups"] if g["name"] == CLI_GROUP_FALLBACK)
        self.assertEqual(cli_group["type"], "fallback")
        self.assertEqual(cli_group["proxies"], ["B | 日本01", "B | 美国01"])

        # 23010 与 23011 隧道监听正确生成并指向 CLI 故障转移组
        tunnels = [x for x in mihomo_cfg["listeners"] if x["type"] == "tunnel"]
        self.assertEqual(len(tunnels), 2)
        self.assertEqual({t["port"]: t["target"] for t in tunnels}, {23010: "us.example-resi.com:3010", 23011: "sg.example-resi.com:3010"})
        self.assertTrue(all(t["proxy"] == CLI_GROUP_FALLBACK for t in tunnels))

    def test_validate_mihomo_config_hides_console_on_windows(self) -> None:
        """确保 Windows 下调用 mihomo-pool -t 时传入 CREATE_NO_WINDOW，防止定时任务闪现黑框。"""
        fake_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with mock.patch.object(sync_pool.subprocess, "run", return_value=fake_res) as mocked_run:
            validate_mihomo_config(Path("mihomo-pool.exe"), Path("cfg"), Path("pool.yaml"))
            mocked_run.assert_called_once()
            if os.name == "nt":
                self.assertEqual(mocked_run.call_args.kwargs.get("creationflags"), subprocess.CREATE_NO_WINDOW)
            else:
                self.assertNotIn("creationflags", mocked_run.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
