# 网页版 TapTap 授权 · 跨域中继部署说明（一次性，约 2 分钟）

## 为什么需要这一步？

GitHub Pages 上的网页是纯静态站点，本身可以完成 TapTap 设备码授权、登录 Phigros 云端（LeanCloud）、下载并解密存档、在浏览器里分析成绩。
唯一被浏览器拦住的请求是获取 TapTap 账号资料：

```
GET https://open.tapapis.cn/account/profile/v1?client_id=...
Authorization: MAC id="...", ts="...", nonce="...", mac="..."
```

这个接口**不返回任何 CORS 响应头**，所以浏览器里的 JS 读不到它的内容。我们需要一个只做「原样转发这一个请求」的小中继。
下面使用 Cloudflare Workers 免费版（每天 10 万次请求，个人使用远远够用，不需要绑卡）。

> 中继只转发 `open.tapapis.cn/account/profile/v1` 这一个地址，不记录、不存储任何令牌；
> TapTap 的 `mac_key` 只在本次请求内经过中继，不会被保存。

## 部署步骤（网页操作，不用下载任何东西）

1. 打开 <https://dash.cloudflare.com/> 注册 / 登录 Cloudflare 账号（免费）
2. 左侧菜单进入 **Workers & Pages** → 点 **Create** → 选择 **Create Worker**
3. 给 Worker 起个名字（例如 `phigros-relay`），点 **Deploy**
4. 部署后点 **Edit code**（编辑代码），把编辑器里的默认代码**全部删掉**，粘贴本仓库 `serverless/cloudflare-worker.mjs` 的全部内容
5. 点右上角 **Deploy** 保存发布
6. 复制这个 Worker 的访问地址，形如：`https://phigros-relay.你的子域名.workers.dev`
7. 把这个地址填进 `docs/index.html` 里的这一行（引号内）：

   ```js
   var PROFILE_RELAY = "https://phigros-relay.你的子域名.workers.dev";
   ```

   提交并推送后，GitHub Pages 更新（约 1 分钟），网页版授权就完整可用了。

> 如果只是本机测试：也可以把地址暂时填在本地 `docs/index.html` 里，用任意静态服务器打开 `docs/` 测试。

## 它做了什么 / 没做什么

| 请求 | 处理 |
| --- | --- |
| `OPTIONS /profile` | 返回 CORS 预检头（仅允许 `https://mygainly.github.io` 与本机 localhost） |
| `GET /profile?url=<encoded>` | 校验目标必须是 `https://open.tapapis.cn/account/profile/v1`，带上 `Authorization` 原样转发，原样返回响应体 + CORS 头 |
| 其它任何路径 / 方法 / 目标地址 | 直接拒绝（400 / 403 / 404） |

- 不保存任何请求日志到存储或数据库
- 不转发除 `Authorization` 以外的任何请求头
- 后端只返回 TapTap 官方接口的原始响应

## 本地验证 Worker 逻辑（可选）

无需 Cloudflare 账号，可以用 Node 22 跑一下模拟请求（仓库里有对应测试）：

```bash
python -m unittest tests.test_js_worker -v
```
