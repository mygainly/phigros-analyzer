# Phigros 账号分析器 · phigros-analyzer

一个 **零第三方依赖** 的 Phigros 账号分析工具：**用 TapTap 扫码登录直接导入自己的云端存档**（也可以读本地存档或成绩 JSON），计算 RKS / B19，用图表直观展示账号的**优势与短板**，并导出一份「现在应该练哪些曲子」的推荐清单。

> 非官方工具，与 Pigeon Games 无关。分析计算全部在本地完成，不会上传成绩；使用 `--taptap` 时只会以只读方式访问 TapTap / Phigros 官方云端接口来读取你自己的存档，不会修改云端数据。

![报告预览](docs/preview.png)

在线预览（GitHub Pages，示例账号）：<https://mygainly.github.io/phigros-analyzer/>（仓库 Settings → Pages 把 Source 设为 “GitHub Actions” 后生效）

---

## ✨ 功能

- **读取多种成绩来源**
  - **`--taptap`：TapTap 账号扫码登录**，自动从 Phigros 云端拉取自己的存档并分析（支持国服 / 国际服；登录会话保存在本机，下次免扫码）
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

# 1) 用自己的 TapTap 账号导入（推荐）：扫码 → 自动下载云存档 → 生成报告
python main.py --taptap -o out --open

# 2) 用示例账号预览效果（不需要账号）
python main.py --demo -o out --open

# 3) 分析本地备份存档 / 成绩 JSON
python main.py 你的存档.zip -o out --name 你的昵称 --open
python main.py examples/sample_scores.json -o out

# 4) 退出登录：清除本机保存的 TapTap 会话
python main.py --logout
```

Windows 上如果 `python` 不可用，可以试试 `py main.py ...`；或者直接**双击项目目录里的 `start_taptap.bat`**，它会自动执行 `python main.py --taptap -o out --open`。

### 命令行参数

| 参数 | 说明 |
| --- | --- |
| `input` | 输入文件：备份存档 `zip` / 成绩 JSON / 解密后的 `gameRecord`（使用 `--demo` 时可省略） |
| `--demo` | 使用离线合成的示例账号 |
| `--profile {casual,balanced,accuracy,breadth,pushing}` | 示例账号的玩家画像（默认 `balanced`） |
| `--taptap` | 用 TapTap 扫码登录，从 Phigros 云端导入自己的存档 |
| `--region {china,global}` | TapTap 区服：`china` 国服（默认）/ `global` 国际服 |
| `--relogin` | 忽略本机保存的会话，强制重新扫码登录 |
| `--no-browser` | 不自动打开浏览器登录页（只打印链接和验证码，适合无图形界面） |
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
| `cloud_save_backup.zip` | 仅 `--taptap` 时生成：从云端下载的存档备份，之后可以离线分析 |

`recommendations.csv` 的列：

`排名, 类别, 曲名, 曲师, 难度, 定数, 当前准确率(%), 当前分数, 当前评级, 当前单曲RKS, 目标准确率(%), 目标说明, 目标单曲RKS, 预计RKS提升, 推荐理由, 攻略链接`

---

## 📥 怎么导入自己的成绩？

### 方式一：TapTap 账号扫码登录（推荐）

```bash
python main.py --taptap -o out --open
```

流程：

1. 命令会请求一次登录授权，并**自动在浏览器打开 TapTap 登录页**（终端也会打印二维码链接和 6 位手动验证码；装在终端里的话还可以 `pip install qrcode` 直接在终端显示二维码）
2. 在页面上登录你的 TapTap 账号并确认授权：点页面右上角的扫码图标可以用 **TapTap App** 扫码，也可以直接用手机号 / 邮箱登录；手机端也可以打开终端里打印的链接或用 TapTap App 扫描二维码
3. 工具用这次授权登录 Phigros 的云端服务，**只读**地取回你的存档，保存为 `out/cloud_save_backup.zip`，然后照常生成报告与练习推荐

细节说明：

- **免重复扫码**：登录成功后拿到的会话令牌会保存在本机 `~/.phigros_analyzer/session.json`（仅当前用户可读写），下次 `--taptap` 直接复用；想换账号或会话失效时加 `--relogin`，不再使用时执行 `python main.py --logout` 清除
- **区服**：默认国服 `china`，国际服账号请加 `--region global`（两套账号数据不互通）
- **只读**：全程只查询和下载云存档，不会修改、上传任何游戏数据
- **安全提示**：`session.json` 相当于你云存档的读取凭证，请不要把它发给别人，也不要提交到 Git 仓库（本项目已把它放在用户目录，不在仓库内）
- **没有云存档？** 提示「这个账号还没有 Phigros 云存档」时，请先在游戏内登录 TapTap 并完成一次云存档同步
- **网络**：需要能访问 `accounts.tapapis.cn`、`open.tapapis.cn` 与 Phigros 的 LeanCloud 接口（`*.tapapis.cn` / `*.tapapis.com`）；失败时会给出具体原因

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
│  └─ data/songs.json          # 曲目数据（332 首，见下方数据来源）
├─ examples/
│  ├─ sample_scores.json       # 成绩 JSON 格式示例
│  └─ demo_save.zip            # 合成的示例备份存档（加密 zip）
├─ tools/build_song_db.py      # 合并原始曲目资料生成 data/songs.json
├─ tests/                      # 单元测试（标准库 unittest，85 个用例）
├─ docs/                       # GitHub Pages 示例页面（index.html + 预览图）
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

覆盖：AES 测试向量与往返加解密、`gameRecord` 二进制读写与未知尾部跳过、zip 存档读写、各种输入格式识别、RKS / B19 公式、六维分析与推荐算法的边界情况、HTML 转义、TapTap 登录协议与本地会话（用假网络层模拟，不发真实请求）、命令行端到端流程。CI 会在 Python 3.10–3.14 上自动运行。

---

## 📊 数据来源与致谢

- 曲目定数、曲师、谱师、谱面信息：整理自社区项目 [Catrong/phi-plugin](https://github.com/Catrong/phi-plugin) 的 `info.csv`
- 中文曲包、曲目别名、B 站攻略链接：整理自社区项目 [V-Wndr/Phigros_Songinfo](https://github.com/V-Wndr/Phigros_Songinfo) 的 `songlist.json`
- 存档二进制格式、加密参数，以及 TapTap OAuth2 设备码登录 / LeanCloud 读取云存档的协议流程，参考了社区公开资料 [lamadaemon/phigros-save-manager](https://github.com/lamadaemon/phigros-save-manager)、[BL-BlueLighting/PhigrosLibrary-CSharp](https://github.com/BL-BlueLighting/PhigrosLibrary-CSharp) 等（本项目为独立的纯标准库实现）
- 曲目名称、定数等事实数据的版权归 Pigeon Games 及各曲师所有；本项目仅用于非商业的个人学习与练习参考

---

## 📄 License

代码以 [MIT License](LICENSE) 开源。
