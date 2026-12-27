# Phigros 账号分析器 · phigros-analyzer

一个 **零第三方依赖** 的 Phigros 账号分析工具：**在网页里点击按钮授权 TapTap 账号，直接导入自己的云端存档**（也可以读本地存档或成绩 JSON），计算 RKS / B19，用图表直观展示账号的**优势与短板**，并导出一份「现在应该练哪些曲子」的推荐清单。

> 非官方工具，与 Pigeon Games 无关。分析计算全部在本地完成，不会上传成绩；导入 TapTap 账号时只会以只读方式访问 TapTap / Phigros 官方云端接口来读取你自己的存档，不会修改云端数据。

![报告预览](docs/preview.png)

在线体验（GitHub Pages）：<https://mygainly.github.io/phigros-analyzer/> —— **授权登录入口页**（支持网页版直接授权 TapTap，也可以连接本机工具）。合成示例报告：<https://mygainly.github.io/phigros-analyzer/demo.html>

---

## ✨ 功能

- **读取多种成绩来源**
  - **网页直接授权（无需下载任何文件）**：打开 GitHub Pages 页面点 **「直接授权登录（网页版）」**，在浏览器里完成 TapTap 授权 → 只读下载云存档 → 在浏览器里解密、解析、分析并展示 RKS / 画像 / 推荐，可下载 CSV / Markdown；会话保存在本浏览器，下次自动导入（需要 `serverless/` 里的一个免费跨域中继，部署一次后所有访问者都可用）
  - **`--web`：本地网页授权** —— 运行后打开一个本机网页，点击页面上的 **「直接授权登录」** 按钮打开 TapTap 官方授权页（或直接扫页面上的二维码）→ 确认后自动下载云存档、生成分析报告并展示要点
  - **`--taptap`：终端里完成 TapTap 扫码登录**，自动从 Phigros 云端拉取自己的存档并分析（支持国服 / 国际服；登录会话保存在本机，下次免扫码）
  - Phigros 备份存档 `zip`（自动解密 `gameRecord` / `user` / `gameProgress`，内置纯 Python 的 AES-256-CBC 实现）
  - 解密后的 `gameRecord` 二进制文件
  - 简洁的成绩 JSON（见 [`examples/sample_scores.json`](examples/sample_scores.json)）
  - phi-plugin 风格、顶层带 `gameRecord` 字段的 `save.json`
- **官方口径的 RKS / B19**：`RKS = (B19 之和 + 最高 φ 单曲 RKS) / 20`
- **六维能力画像**：准度、收歌力、广度、稳定性、上限、越级力 —— 一眼看出你是「准度收歌型」「广度探索型」还是「上限突破型」
- **直观的可视化报告**（单个自包含 HTML，内联 CSS / SVG / JS，可离线打开，支持浅色 / 深色）
  - 六维雷达图
  - 各定数段平均达成率柱状图
  - 曲包表现排行（带当前 RKS 参考线）
  - B19 成绩表、优势 / 短板卡片（附具体数字依据与练习建议）
- **练习推荐导出**：按「收歌·冲 φ」「推分·已玩谱面」「补齐·低于自身水平」「补池·同水平新曲」「越级·高难挑战」五类给出推荐曲目，并估算每首的**预计 RKS 提升**，导出为 `recommendations.csv`（Excel 可直接打开）与 `recommendations.md`
- **离线示例账号**：`--demo` 用固定种子合成一个示例账号，不提供存档也能先看效果

---

## 🚀 快速开始

需要 **Python 3.10+**，不需要安装任何第三方库。

```bash
git clone https://github.com/mygainly/phigros-analyzer.git
cd phigros-analyzer

# 1) 网页授权导入（推荐）：打开本机网页 → 点击授权 TapTap → 自动下载云存档并生成报告
python main.py --web

# 2) 用示例账号预览效果（不需要账号）
python main.py --demo -o out --open

# 3) 分析本地备份存档 / 成绩 JSON
python main.py 你的存档.zip -o out --name 你的昵称 --open
python main.py examples/sample_scores.json -o out

# 4) 退出登录：清除本机保存的 TapTap 会话
python main.py --logout
```

Windows 上如果 `python` 不可用，可以试试 `py main.py ...`；或者直接**双击项目目录里的 `start_taptap.bat`**，它会自动执行 `python main.py --taptap --web --lan -o out`，打开本地网页授权界面（同时开启局域网访问，方便用 iPhone / Android 手机授权）。

### 命令行参数

| 参数 | 说明 |
| --- | --- |
| `input` | 输入文件：备份存档 `zip` / 成绩 JSON / 解密后的 `gameRecord`（使用 `--demo` 时可省略） |
| `--demo` | 使用离线合成的示例账号 |
| `--profile {casual,balanced,accuracy,breadth,pushing}` | 示例账号的玩家画像（默认 `balanced`） |
| `--web` | 启动本地网页授权界面（只监听 `127.0.0.1`）：在网页中点击授权 TapTap、查看分析摘要与报告（可单独使用，也可与 `--taptap` 同用） |
| `--taptap` | 在终端里发起 TapTap 扫码登录，从 Phigros 云端导入自己的存档 |
| `--region {china,global}` | TapTap 区服：`china` 国服（默认）/ `global` 国际服 |
| `--relogin` | 忽略本机保存的会话，强制重新扫码登录（终端模式） |
| `--lan` | 配合 `--web`：允许同一 Wi-Fi 下的手机（iPhone / Android）访问本机授权页面，电脑页面会显示手机访问二维码 |
| `--no-browser` | 不自动打开浏览器（`--web` 时改为只打印本地页面地址；终端模式只打印链接和验证码） |
| `--logout` | 清除本机保存的 TapTap 会话并退出 |
| `--name 名称` | 显示在报告里的玩家名（默认使用 TapTap 昵称 / 存档内信息，可用它覆盖） |
| `-o, --output DIR` | 输出目录（默认 `out`） |
| `--top N` | 「今日推荐」展示的条数（默认 10） |
| `--open` | 生成后用浏览器打开报告 |
| `--quiet` | 不在终端打印摘要 |

### 输出文件

| 文件 | 内容 |
| --- | --- |
| `report.html` | 完整可视化报告（自包含，可直接分享、打印） |
| `recommendations.csv` | 全部练习推荐（UTF-8 带 BOM，Excel 可直接打开） |
| `recommendations.md` | 今日 Top N + 按类别分组的推荐清单（Markdown） |
| `cloud_save_backup.zip` | 通过 TapTap 导入时生成：从云端下载的存档备份，之后可以离线分析 |

`recommendations.csv` 的列：

`排名, 类别, 曲名, 曲师, 难度, 定数, 当前准确率(%), 当前分数, 当前评级, 当前单曲RKS, 目标准确率(%), 目标说明, 目标单曲RKS, 预计RKS提升, 推荐理由, 攻略链接`

---

## 📥 怎么导入自己的成绩？

### 方式零：网页直接授权（无需下载，打开 GitHub Pages 就能用）

打开 <https://mygainly.github.io/phigros-analyzer/>：

1. 点击 **「直接授权登录（网页版）」**（或「用二维码授权（网页版）」），在新打开的 TapTap 官方授权页登录并确认授权
2. 页面会**在你的浏览器里**依次完成：获取 TapTap 账号资料 → 登录 Phigros 云端 → 只读查询并下载你自己的云存档 → 解密 zip → 解析 `gameRecord` → 计算 RKS / B19、六维画像、优势短板与练习推荐，并直接显示结果
3. 推荐 CSV / Markdown 可在结果区直接下载；登录会话只保存在当前浏览器的 `localStorage` 中（可随时点「退出登录」清除），下次打开页面自动导入

> **一次性部署说明**（部署好后所有访问者都能「一键授权」，无需下载任何东西）：浏览器可以直接调用 TapTap 设备码接口与 Phigros 的 LeanCloud 接口（它们返回 CORS 头），但 TapTap 的账号资料接口 `open.tapapis.cn` **没有 CORS 头**，浏览器无法直接读取。所以网页版授权需要一个只转发这一个请求的小中继：
>
> **方式 A（一键部署，推荐）**：点击 [![Deploy to Cloudflare Workers](https://deploy.workers.cloudflare.com/button)](https://deploy.workers.cloudflare.com/?url=https://github.com/mygainly/phigros-analyzer) ，用 Cloudflare 账号登录并按提示点 Deploy（仓库根目录已带 `wrangler.toml`，入口是 `serverless/cloudflare-worker.mjs`），完成后复制得到的 `https://phigros-relay.xxx.workers.dev` 地址，填到 `docs/index.html` 里的 `PROFILE_RELAY = ""` 引号内并 push。
> **方式 B（手动粘贴，约 2 分钟）**：按 [`serverless/README.md`](serverless/README.md) 在 Cloudflare Workers 控制台新建 Worker，粘贴 `serverless/cloudflare-worker.mjs` 的内容并 Deploy。
>
> 中继只转发 `open.tapapis.cn/account/profile/v1`，不记录任何令牌；其它接口仍由浏览器直连官方域名。
> 在配置中继之前，网页版的授权按钮会提示部署说明，本机工具方式（见下方方式一）不受影响。

### 📱 在 iPhone / Android 上安装成 App（PWA）

页面内置了 PWA 支持（`manifest.webmanifest` + Service Worker + App 图标）：

- **iPhone**：用 **Safari** 打开 <https://mygainly.github.io/phigros-analyzer/> → 底部「分享」→ **添加到主屏幕** → 桌面会出现「Phigros分析」图标，点开是全屏独立界面（无需 App Store、无需签名；界面资源可离线打开，授权仍需联网）
- **Android**：Chrome 菜单 →「添加到主屏幕 / 安装应用」

> 说明：受 iOS 限制，在 Windows 上无法编译并签名真正上架 App Store 的原生 `.ipa`（需要 macOS + Xcode + Apple 开发者签名）。PWA 是 iPhone 上免签名「像 App 一样安装使用」的标准方案；它和网页共用同一套浏览器端分析引擎与授权流程。

### 方式一：本地网页授权（本机工具）

```bash
python main.py --web
# Windows 也可以直接双击 start_taptap.bat
```

运行后会在终端打印一个本机地址（默认 `http://127.0.0.1:8765/`）并自动用浏览器打开——这是只在你电脑上运行的临时页面：

1. 页面会自动检查本机保存的 TapTap 会话：有有效会话就直接导入分析，**不用再点任何东西**
2. 没有会话时，页面会显示 **二维码**、6 位验证码和有效期倒计时，并提供醒目的 **「直接授权登录（打开 TapTap 授权页）」** 按钮：
   - 点击 **「直接授权登录」** 会在新标签页直接打开 TapTap 官方授权页，在页面里登录 TapTap 账号并点击确认授权即可，本页会自动继续
   - 也可以用手机 **TapTap App** 直接扫页面上的二维码（授权页、出错页上也有「直接授权登录」/「用二维码授权」两个按钮可选）
3. 手机或网页上确认后，页面状态自动更新：下载云存档 → 分析成绩 → 生成报告
4. 完成后页面直接显示 RKS、账号画像、优势 / 短板与今日推荐 Top 5，并提供「打开完整报告」「下载推荐 CSV / Markdown」按钮；文件同时保存在 `out/` 目录

分析完成后页面底部还有「直接授权登录」和「显示二维码授权」两个按钮：前者在新标签页直接打开 TapTap 授权页，后者在当前页面显示二维码，用来切换 TapTap 账号或重新授权。页面上的「重新获取二维码」可刷新过期二维码，「关闭本地服务」或终端里按 `Ctrl+C` 结束服务。

**用 iPhone / Android 手机授权**（`--lan`）：

1. 双击 `start_taptap.bat`（或运行 `python main.py --web --lan`），电脑和手机连接**同一个 Wi-Fi**
2. 电脑页面会多出「用手机（iPhone / Android）授权」卡片：用 **iPhone 相机 / 安卓相机扫上面的二维码**，或在手机浏览器输入卡片上的地址（形如 `http://192.168.x.x:8765/`）
3. 手机打开的是适配了窄屏的授权页：点 **「直接授权登录」**，在手机 Safari / 浏览器里用手机号或 TapTap 账号登录并确认授权即可，电脑上的页面状态会自动同步
4. 首次使用如果 Windows 防火墙弹出提示，请点「允许访问」（只允许专用/家庭网络即可）

> 安全提示：`--lan` 会让同一局域网内的设备可以访问本机授权页（页面只包含登录状态与分析摘要，不包含会话令牌）；在公共 Wi-Fi 下建议不加 `--lan`，用回本机 `127.0.0.1` 授权即可。

**GitHub Pages 授权入口页**：也可以直接打开 <https://mygainly.github.io/phigros-analyzer/>。
- 如果本机工具（`start_taptap.bat` / `python main.py --web`）正在运行，页面会自动检测到 `127.0.0.1:8765` 并接管完整授权界面：二维码、「直接授权登录」、分析结果都在这个网页里显示，本机服务已为本仓库的 Pages 来源开启跨域授权
- 没检测到本机服务时，页面会给出三步启动说明和 ZIP 下载按钮
- 为什么不能在 Pages 上完全脱离本机运行？GitHub Pages 是纯静态站点，没有后台服务器；而 TapTap 的账号资料接口（`open.tapapis.cn`）不允许浏览器跨域读取。所以授权和读取云存档必须在自己的电脑上完成，账号数据不经过任何第三方服务器

> 如果更习惯待在终端里，也可以用 `python main.py --taptap -o out --open`：流程相同，只是二维码链接、验证码和进度都打印在终端，浏览器打开 TapTap 官方授权页完成确认。

通用细节说明：

- **免重复扫码**：登录成功后拿到的会话令牌会保存在本机 `~/.phigros_analyzer/session.json`（仅当前用户可读写），下次直接复用；想换账号或会话失效时用页面上的「重新授权」或 `--relogin`，不再使用时执行 `python main.py --logout` 清除
- **只读自己账号**：先用 `users/me` 拿到当前登录账号自己的 id，再按该用户过滤查询云存档（`_GameSave` 表里存着所有玩家的存档，不能直接取第一条），并校验返回记录确实属于当前账号；全程不会修改、上传任何游戏数据
- **区服**：默认国服 `china`，国际服账号请加 `--region global`（两套账号数据不互通）
- **安全提示**：`session.json` 相当于你云存档的读取凭证，请不要把它发给别人，也不要提交到 Git 仓库（本项目已把它放在用户目录，不在仓库内）；本地网页只监听 `127.0.0.1`，不会暴露到局域网
- **没有云存档？** 提示「这个账号还没有 Phigros 云存档」时，请先在游戏内登录 TapTap 并完成一次云存档同步
- **网络**：需要能访问 `accounts.tapapis.cn`、`open.tapapis.cn` 与 Phigros 的 LeanCloud 接口（`*.tapapis.cn` / `*.tapapis.com`）；失败时页面或终端会给出具体原因

> 协议基于社区公开的 TapTap OAuth2 设备码流程与 LeanCloud 登录方式实现，全部使用 Python 标准库（`urllib` / `hmac` / `hashlib`），没有新增第三方依赖。如果 TapTap 或游戏官方将来调整接口，可能需要更新 `phigros_analyzer/taptap.py`。

### 方式二：备份存档 zip

游戏云存档本身就是一个 zip：里面是 `gameRecord`、`gameProgress`、`gameKey`、`settings`、`user` 五个条目，每个条目 = 1 字节版本号 + AES-256-CBC 密文。除了用上面的 `--taptap` 自动下载（生成 `cloud_save_backup.zip`），你也可以把已导出的 `.zip` 直接传给本工具离线分析：

```bash
python main.py save.zip -o out
```

纯本地文件模式下完全不联网、不上传。

### 方式三：成绩 JSON

不想处理存档，也可以直接写一个 JSON（每首曲子每个难度一条记录）：

```json
{
  "player": "你的昵称",
  "records": [
    {"song": "Glaciaxion.SunsetRay", "difficulty": "IN", "accuracy": 98.7, "fc": true},
    {"song": "Distorted Fate",        "difficulty": "IN", "score": 965000},
    {"title": "Credits", "diff": "AT", "acc": 93.4}
  ]
}
```

- `song` / `title` / `song_id`：曲目 id、曲名或别名均可
- `difficulty` / `diff`：`EZ` / `HD` / `IN` / `AT`（也接受 `0~3` 或 `LEGACY`→`AT`）
- `accuracy` / `acc`（百分比）与 `score` 至少填一个；只填分数时会按分数公式反推准确率
- `fc` 可选；`score` 达到 `1000000` 自动视为 φ

更多示例见 [`examples/sample_scores.json`](examples/sample_scores.json)。

### 方式四：其他格式

- **解密后的 `gameRecord` 文件**：直接作为 `input` 传入即可
- **phi-plugin 风格的 `save.json`**（顶层含 `gameRecord` 字典）：会自动识别

---

## 📐 分析口径

### RKS / B19

- 单曲 RKS：`定数 × ((准确率 − 55) / 45)²`（准确率 < 70% 记 0；100% 即 φ）
- B19：所有有效成绩中单曲 RKS 最高的 19 个
- φ 加成：所有 φ 成绩中最高的单曲 RKS（与 B19 里是否已有它无关，会再计一次）
- **总 RKS = (B19 之和 + φ 加成) / 20**；有效成绩不足 19 条时，分母仍为 20

### 六大能力维度（0–100 分）

这些分数是**相对当前 RKS 的画像指标**（不是官方数据），六项都越高越好：

| 维度 | 衡量什么 | 原始指标 |
| --- | --- | --- |
| 准度 | 主力谱面的准确率水平 | 前 20 曲的平均达成率（单曲 RKS / 定数） |
| 收歌力 | 把已上手的谱面收成 FC / φ 的能力 | 主力区间（RKS ± 1）内 FC/φ 的占比 |
| 广度 | 可上分曲池的覆盖程度 | 定数 ≥ RKS − 1 的谱面中已游玩的占比 |
| 稳定性 | 同难度下的发挥是否稳定 | 主力区间内达成率围绕「达成率—定数」拟合线的残差标准差（只看准确率 ≥ 85% 的成绩） |
| 上限 | 有没有一枝独秀的「绝活」 | 最强单曲 RKS 比总 RKS 高多少 |
| 越级力 | 打高于自己水平的谱面时的表现 | 定数高于 RKS 0.4 以上的谱面平均达成率 |

得分最高 / 最低的两项分别作为「优势」与「短板」展示，并自动给出对应的说明与练习建议；再根据优势组合给出一个账号画像标签（如「准度收歌型」「广度探索型」「上限突破型」等）。

> 达成率与准确率的换算：`达成率 100% = 准确率 100%（φ）`，`达成率 85% ≈ 准确率 96.5%`，`达成率 70% ≈ 准确率 91.7%`。

### 曲包表现

按曲包统计已游玩谱面的平均单曲 RKS，并与当前 RKS 比较（只展示游玩数 ≥ 3 的曲包；样本足够时，最擅长 / 相对薄弱的曲包从游玩数 ≥ 5 / ≥ 4 的曲包里选）。

### 练习推荐

1. 用你**自己的成绩**拟合「定数 → 达成率」个人曲线（定数 ≥ RKS − 3 的有效成绩做最小二乘直线拟合）
2. 为每个谱面估算一个现实可达的目标：
   - **收歌·冲 φ**：已玩、达成率 ≥ 94.5% 且未 φ → 目标 100%
   - **推分·已玩谱面**：已玩但低于「个人曲线 + 上浮量」，且定数 ≤ RKS + 1 → 目标为个人曲线 + 上浮量
   - **补齐·低于自身水平**：已玩且明显低于个人曲线（低 5 个百分点以上）→ 目标回到个人平均水平
   - **补池·同水平新曲**：未游玩、定数在 RKS − 1 ~ RKS + 0.8 → 目标为个人曲线 + 上浮量
   - **越级·高难挑战**：未游玩、定数在 RKS + 0.8 ~ RKS + 1.8 → 目标为个人曲线，主要用来练手
3. 把目标成绩代入 RKS 公式**精确重算**，得到「预计 RKS 提升」
4. 按「预计提升 + 类别权重 + 当前最弱维度的加权」排序；同一谱面只保留一条推荐

> 预计提升是基于个人曲线的估算，只是练习方向的参考，并非保证；越高的定数外推越不可靠，所以上浮量会随定数升高而收缩。

---

## 🗂 项目结构

```
phigros-analyzer/
├─ main.py                     # 入口：python main.py ...
├─ start_taptap.bat            # Windows 双击即可运行 TapTap 导入
├─ phigros_analyzer/
│  ├─ cli.py                   # 命令行参数与终端摘要
│  ├─ crypto.py                # 纯 Python AES-256-CBC + 存档条目加解密
│  ├─ savefile.py              # 存档 zip 读取、二进制解析 / 写入
│  ├─ records.py               # 统一成绩模型、各种输入格式识别
│  ├─ songs.py                 # 曲目数据库加载与查找
│  ├─ rating.py                # 单曲 RKS、B19 / 总 RKS
│  ├─ analysis.py              # 六维画像、分段 / 曲包统计、优势与短板
│  ├─ recommend.py             # 练习推荐算法与 CSV / Markdown 导出
│  ├─ report.py                # 自包含 HTML 报告（内联 SVG 图表）
│  ├─ sample.py                # 合成示例账号（--demo）
│  ├─ taptap.py                # TapTap 扫码登录 + Phigros 云存档下载（纯标准库）
│  ├─ webserver.py             # 本地网页授权界面（http.server + 内联页面）
│  ├─ web/qrcode.min.js        # 二维码生成（qrcodejs，MIT License）
│  └─ data/songs.json          # 曲目数据（332 首，见下方数据来源）
├─ examples/
│  ├─ sample_scores.json       # 成绩 JSON 格式示例
│  └─ demo_save.zip            # 合成的示例备份存档（加密 zip）
├─ tools/build_song_db.py      # 合并原始曲目资料生成 data/songs.json
├─ tests/                      # 单元测试（标准库 unittest，107 个用例）
├─ docs/                       # GitHub Pages / PWA：index.html 授权入口页（网页直接授权 + 本机工具入口）、
│                              #   phigros-core.js（浏览器端解密/解析/分析/推荐）、songs.json（曲库）、
│                              #   manifest.webmanifest、sw.js、icon-*.png、apple-touch-icon.png（PWA / iPhone 主屏幕图标）、
│                              #   demo.html 合成示例报告、qrcode.min.js
├─ serverless/                 # 网页版授权所需的跨域中继（Cloudflare Worker 源码 + 部署说明）
├─ wrangler.toml / package.json # Cloudflare「一键部署」按钮使用的 Worker 配置
└─ .github/workflows/          # CI 测试 + Pages 部署
```

---

## 🔄 更新曲目数据

`phigros_analyzer/data/songs.json` 目前包含 332 首曲目（曲名、曲师、谱师、EZ/HD/IN/AT 定数、中文曲包、别名、B 站攻略链接）。游戏更新新曲后，可以重新生成：

```bash
# 从 GitHub API 拉取最新原始数据并合并（raw.githubusercontent.com 访问不了时也能用）
python tools/build_song_db.py --fetch

# 或者用本地下载好的原始文件
python tools/build_song_db.py --info info.csv --songlist songlist.json
```

脚本会列出未能匹配到曲包 / 别名资料的曲目，方便手动补充。

---

## 🧪 测试

```bash
python -m unittest discover -s tests
```

覆盖：AES 测试向量与往返加解密、`gameRecord` 二进制读写与未知尾部跳过、zip 存档读写、各种输入格式识别、RKS / B19 公式、六维分析与推荐算法的边界情况、HTML 转义、TapTap 登录协议与本地会话（用假网络层模拟，不发真实请求）、本地网页服务（状态机、HTTP 路由、二维码刷新、错误处理）、命令行端到端流程；有 Node.js 时还会测试浏览器端核心 `docs/phigros-core.js` 与 Python 实现结果一致，以及 Cloudflare Worker 中继的逻辑。CI 会在 Python 3.10–3.14 上自动运行。

---

## 📊 数据来源与致谢

- 曲目定数、曲师、谱师、谱面信息：整理自社区项目 [Catrong/phi-plugin](https://github.com/Catrong/phi-plugin) 的 `info.csv`
- 中文曲包、曲目别名、B 站攻略链接：整理自社区项目 [V-Wndr/Phigros_Songinfo](https://github.com/V-Wndr/Phigros_Songinfo) 的 `songlist.json`
- 存档二进制格式、加密参数，以及 TapTap OAuth2 设备码登录 / LeanCloud 读取云存档的协议流程，参考了社区公开资料 [lamadaemon/phigros-save-manager](https://github.com/lamadaemon/phigros-save-manager)、[BL-BlueLighting/PhigrosLibrary-CSharp](https://github.com/BL-BlueLighting/PhigrosLibrary-CSharp) 等（本项目为独立的纯标准库实现）
- 本地网页授权页面的二维码由 [davidshimjs/qrcodejs](https://github.com/davidshimjs/qrcodejs)（MIT License，许可证见 `phigros_analyzer/web/qrcodejs.LICENSE`）生成
- 曲目名称、定数等事实数据的版权归 Pigeon Games 及各曲师所有；本项目仅用于非商业的个人学习与练习参考

---

## 📄 License

代码以 [MIT License](LICENSE) 开源。
