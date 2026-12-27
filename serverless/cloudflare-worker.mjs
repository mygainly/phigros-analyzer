/*
 * Phigros 账号分析器 · 跨域中继（Cloudflare Worker，免费版即可）
 *
 * 为什么需要它：
 *   TapTap 的账号资料接口 https://open.tapapis.cn/account/profile/v1 没有返回 CORS 响应头，
 *   浏览器（包括 GitHub Pages 上的纯网页）无法直接 fetch 它。
 *   这个 Worker 只做一件事：把页面发来的 GET /profile?url=... 请求转发给该接口，
 *   并把响应原样返回、附带 CORS 头。
 *
 * 安全约定：
 *   - 只允许转发到 https://open.tapapis.cn/account/profile/v1，别的地址一律拒绝
 *   - 不记录、不存储请求头（Authorization 里的 MAC 凭证只在本次请求内使用）
 *   - 只允许来自 GitHub Pages（及本机 localhost）的页面跨域调用
 *
 * 部署：见同目录 README.md（在 Cloudflare 控制台粘贴本文件内容即可，约 2 分钟）。
 */

const ALLOWED_ORIGINS = ["https://mygainly.github.io"];
const UPSTREAM_ORIGIN = "https://open.tapapis.cn";
const UPSTREAM_PATH = "/account/profile/v1";

function isAllowedOrigin(origin) {
  if (!origin) return false;
  if (ALLOWED_ORIGINS.includes(origin)) return true;
  // 允许本机调试（http://127.0.0.1:任意端口 / http://localhost:任意端口）
  return /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(origin);
}

function corsHeaders(origin) {
  return {
    "Access-Control-Allow-Origin": origin,
    "Vary": "Origin",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization",
    "Access-Control-Max-Age": "600",
  };
}

export default {
  async fetch(request) {
    const origin = request.headers.get("Origin") || "";
    if (!isAllowedOrigin(origin)) {
      return new Response("Origin not allowed", { status: 403 });
    }
    const cors = corsHeaders(origin);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }
    const url = new URL(request.url);
    if (request.method !== "GET" || url.pathname !== "/profile") {
      return new Response("Not Found", { status: 404, headers: cors });
    }

    // 只允许转发到 TapTap 账号资料接口
    let target;
    try {
      target = new URL(url.searchParams.get("url") || "");
    } catch (e) {
      return new Response("Bad url", { status: 400, headers: cors });
    }
    if (target.origin !== UPSTREAM_ORIGIN || target.pathname !== UPSTREAM_PATH) {
      return new Response("Target not allowed", { status: 400, headers: cors });
    }

    const auth = request.headers.get("Authorization") || "";
    if (!auth.startsWith("MAC ")) {
      return new Response("Missing Authorization", { status: 400, headers: cors });
    }

    let upstream;
    try {
      upstream = await fetch(target.toString(), {
        method: "GET",
        headers: { Authorization: auth, Accept: "application/json" },
        redirect: "manual",
      });
    } catch (e) {
      return new Response(JSON.stringify({ error: "upstream_unreachable" }), {
        status: 502,
        headers: { ...cors, "Content-Type": "application/json; charset=utf-8" },
      });
    }

    const body = await upstream.arrayBuffer();
    return new Response(body, {
      status: upstream.status,
      headers: {
        ...cors,
        "Content-Type": upstream.headers.get("Content-Type") || "application/json; charset=utf-8",
        "Cache-Control": "no-store",
      },
    });
  },
};
