"""Cloudflare Worker 中继（serverless/cloudflare-worker.mjs）的逻辑测试（需要 Node.js）。"""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

NODE_SCRIPT = r"""
const { pathToFileURL } = require("url");
const workerPath = process.argv[2];
(async () => {
  const worker = (await import(pathToFileURL(workerPath).href)).default;
  const upstreamCalls = [];
  globalThis.fetch = async (url, opts) => {
    upstreamCalls.push({ url: String(url), opts: opts || {} });
    return new Response(JSON.stringify({ data: { openid: "o1", unionid: "u1", name: "N" } }), {
      status: 200, headers: { "Content-Type": "application/json" },
    });
  };
  const ORIGIN = "https://mygainly.github.io";
  const TARGET = "https://open.tapapis.cn/account/profile/v1?client_id=rAK3FfdieFob2Nn8Am";
  const out = {};

  let r = await worker.fetch(new Request("https://relay.example/profile", {
    method: "OPTIONS",
    headers: { Origin: ORIGIN, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "Authorization" },
  }));
  out.options_status = r.status;
  out.options_origin = r.headers.get("Access-Control-Allow-Origin");
  out.options_headers = r.headers.get("Access-Control-Allow-Headers");

  r = await worker.fetch(new Request("https://relay.example/profile", {
    method: "OPTIONS", headers: { Origin: "https://evil.example.com" },
  }));
  out.evil_status = r.status;
  out.evil_origin = r.headers.get("Access-Control-Allow-Origin");

  r = await worker.fetch(new Request("https://relay.example/profile?url=" + encodeURIComponent(TARGET), {
    headers: { Origin: ORIGIN, Authorization: 'MAC id="K", ts="1", nonce="n", mac="m"' },
  }));
  out.get_status = r.status;
  out.get_origin = r.headers.get("Access-Control-Allow-Origin");
  out.get_body = await r.text();
  out.upstream_url = upstreamCalls[0] && upstreamCalls[0].url;
  out.upstream_auth = upstreamCalls[0] && upstreamCalls[0].opts.headers.Authorization;

  r = await worker.fetch(new Request("https://relay.example/profile?url=" + encodeURIComponent("https://evil.example.com/x"), {
    headers: { Origin: ORIGIN, Authorization: 'MAC id="K"' },
  }));
  out.bad_target = r.status;
  out.upstream_after_bad = upstreamCalls.length;

  r = await worker.fetch(new Request("https://relay.example/profile?url=" + encodeURIComponent(TARGET), {
    headers: { Origin: ORIGIN },
  }));
  out.no_auth = r.status;
  out.upstream_after_noauth = upstreamCalls.length;

  r = await worker.fetch(new Request("https://relay.example/other", { headers: { Origin: ORIGIN } }));
  out.other_path = r.status;

  // 本机 localhost 调试来源允许
  r = await worker.fetch(new Request("https://relay.example/profile", {
    method: "OPTIONS", headers: { Origin: "http://127.0.0.1:8899" },
  }));
  out.local_origin_status = r.status;
  out.local_origin = r.headers.get("Access-Control-Allow-Origin");

  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


@unittest.skipUnless(NODE, "需要 Node.js 才能测试 Worker 逻辑")
class TestCloudflareWorker(unittest.TestCase):
    def test_worker_relay_logic(self):
        worker = ROOT / "serverless" / "cloudflare-worker.mjs"
        self.assertTrue(worker.exists())
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "run_worker_test.js"
            script.write_text(NODE_SCRIPT, encoding="utf-8")
            proc = subprocess.run([NODE, str(script), str(worker)], capture_output=True,
                                  text=True, encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)

        # CORS 预检：只放行 GitHub Pages 与 localhost
        self.assertEqual(out["options_status"], 204)
        self.assertEqual(out["options_origin"], "https://mygainly.github.io")
        self.assertIn("Authorization", out["options_headers"])
        self.assertEqual(out["evil_status"], 403)
        self.assertIsNone(out["evil_origin"])
        self.assertEqual(out["local_origin_status"], 204)
        self.assertEqual(out["local_origin"], "http://127.0.0.1:8899")

        # 合法转发：只转发到 TapTap 资料接口，并带上 Authorization
        self.assertEqual(out["get_status"], 200)
        self.assertEqual(out["get_origin"], "https://mygainly.github.io")
        self.assertIn("openid", out["get_body"])
        self.assertTrue(out["upstream_url"].startswith("https://open.tapapis.cn/account/profile/v1"))
        self.assertTrue(out["upstream_auth"].startswith("MAC "))

        # 目标地址白名单 / 必须带 Authorization / 其它路径
        self.assertEqual(out["bad_target"], 400)
        self.assertEqual(out["upstream_after_bad"], 1)
        self.assertEqual(out["no_auth"], 400)
        self.assertEqual(out["upstream_after_noauth"], 1)
        self.assertEqual(out["other_path"], 404)


if __name__ == "__main__":
    unittest.main()
