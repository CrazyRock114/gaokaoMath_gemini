# GaokaoMath 免费部署、图床 CDN 与国内可达架构方案

> **适用版本**：GaokaoMath（1952–2026 高考数学全景题库，775 套试卷 / 16,273 道试题）  
> **定位说明**：本文档以**现有 `Vercel + jsDelivr(@main)` 架构为基线（Baseline）**，结合本仓库实测资源体积与国内网络实况，系统剖析当前免费部署的潜在瓶颈，并提供 **4 套可直接落地的 `$0` / 零边际成本演进方案**、横向决策矩阵及分阶段平滑迁移路线。

---

## 1. 仓库资产实测画像（架构选型基线数据）

所有托管与加速决策均基于本仓库当前磁盘实测数据：

| 资产类别 | 仓库路径 | 文件数 | 实测体积 | 当前托管方式 | 是否进入 Vercel 构建包 |
| :--- | :--- | :---: | :---: | :--- | :---: |
| **结构化题库 DB** | `question_bank/gaokao_math.db` | 1 | **54.2 MB**（含 100% 详析 + 5 索引 + FTS5；`gzip` 后 **15.3 MB**） | Vercel Python Serverless | 是（核心数据） |
| **分析与目录 JSON** | `analysis/gaokao_analysis_data.json` + `question_bank/catalog.json` | 2 | **0.33 MB**（85 KB + 252 KB） | Vercel Serverless / 静态 | 是 |
| **后端共享引擎与入口** | `gaokao_core/` + `api/` + `server.py` | 13 | **~0.19 MB**（纯 Python 标准库） | Vercel Python Serverless | 是 |
| **前端静态资源** | `public/` (`index.html`, `app.js`, `style.css`) | 3 | **0.33 MB**（已移除重复 `web_system/`） | Vercel Static CDN | 是 |
| **题目原图（PNG/JPG/SVG）** | `latex_source/img/` | **4,347** | **134.2 MB**（含新补全 23 张官方配图；中位 ~18 KB，P90 ~50 KB） | `vercel.json` 代理至 jsDelivr | 否（`.vercelignore` 排除） |
| **重绘矢量源码（TikZ）** | `latex_source/img_repaint/` | **320** | **0.90 MB** | `vercel.json` 代理至 jsDelivr | 否（`.vercelignore` 排除） |
| **LaTeX 源码与声明式覆写** | `latex_source/content/` + `data_overrides/` | 780+ | **~33.4 MB**（17.5 MB TeX + 15.9 MB 治理 JSON） | 仅存 GitHub（构建期使用） | 否（`.vercelignore` 排除） |
| **历年官方 PDF 原卷** | `普通高考/` (736) + `春季高考/` (41) | **777** | **~501.5 MB**（含块占用 ~503 MB） | 仅存 GitHub | 否（`.vercelignore` 排除） |
| **整仓工作区 / `.git`** | 全仓库 | — | **工作区 ~737 MB / `.git` ~577 MB** | GitHub 主仓 | — |

> **关键洞察**：
> 1. **在线应用本体紧凑可控**：移除废弃的 `all_questions_summary.json`（8.7 MB）、重复的 `web_system/` 并排除 `data_overrides/`、`tests/`、`latex_source/` 后，Vercel 部署包（Python API + 54.2 MB SQLite + 0.33 MB 前端 + 0.33 MB JSON）未压缩总计约 **55.0 MB**（gzip 传输包约 **15.6 MB**），仅占 Vercel Serverless **250 MB 解压体积上限的 22%**，预留余量充裕。
> 2. **真正拖累 CDN 与迁移的是“胖仓库”结构**：4,347 张题目图片仅 **134.2 MB**（绝大多数为单色/线框数学配图，极易压缩至 **35–48 MB**），但它们与 **501.5 MB 的历史 PDF** 捆绑在同一个 ~737 MB 仓库中。
> 3. **读多写少、完全静态**：题库仅在每年高考后或勘误发版时更新，线上 **100% 为只读查询**（`?mode=ro&immutable=1`），天然适合强边缘缓存甚至纯静态零后端架构。

---

## 2. 当前基线方案剖析：`Vercel + jsDelivr(@main)` 的优势与免费层风险

### 2.1 为什么当前基线能跑通（继续保留为默认基线的理由）
- **零运维、自动 CI/CD**：`git push` 自动部署，Python 标准库（零第三方 pip 依赖）配合 `api/index.py` 直接运行，`vercel.json` 将 `/img/*` 和 `/img_repaint/*` 透明代理至 `https://cdn.jsdelivr.net/gh/CrazyRock114/gaokaoMath_gemini@main/...`。
- **免费额度充足（中小流量）**：Vercel Hobby 免费版提供 **100 GB/月出站流量**、**100 万次 Edge Requests**、**10 万次 Serverless 调用**，个人学习与教研演示完全免费。

### 2.2 四个具体的生产级风险（尤其面向中国大陆访问）

| 风险点 | 具体技术成因 | 对用户体验的实际影响 |
| :--- | :--- | :--- |
| **1. jsDelivr 50 MB GitHub 仓库限额风险** | jsDelivr 对 GitHub 源站存在 **50 MB 仓库/包大小限制**（单文件上限 20 MB）。当前主仓含 503 MB PDF、工作区总计 ~737 MB；一旦某张冷门图片未命中缓存、触发 404 回源或归档/校验回退，极易返回 `403/502 Package size exceeded the configured limit of 50 MB`。 | 历史上 4,347 张插图中冷门年份图片偶发裂图，且问题难以在本地复现。 |
| **2. `@main` 可变分支缓存漂移** | `vercel.json` 指向 `@main` 而非固定 Git Tag（如 `@v1.0.0`）。jsDelivr 对分支引用缓存最长可达 **12 小时～7 天**；若配合过长缓存头，修复文件名大小写或新增补图后浏览器会长期锁死旧 404。 | 修复补图上线后，老用户数天内依然看到破图；且无法按版本回滚资源。 |
| **3. 中国大陆网络可达性与延迟抖动** | ① `cdn.jsdelivr.net` 自 2021 年底大陆 ICP 牌照失效后，大陆流量全部回落海外 Fastly/Cloudflare/Gcore 节点（300ms–1500ms+ 甚至间歇丢包）；<br>② 前端引入的 **`cdn.tailwindcss.com`（Tailwind Play CDN）** 与 **`unpkg.com`（Lucide）** 在国内多地电信/移动网络下超时率极高，且 Play CDN 属于渲染阻塞的浏览器端 JIT 编译；<br>③ Vercel 默认分配的 `*.vercel.app` 域名在中国大陆长期存在 DNS 污染，必须绑定自定义域名才能稳定直连。 | 国内师生首次打开可能白屏 5–15 秒、样式全乱（Tailwind 加载失败）或公式无法渲染（KaTeX 超时）。 |
| **4. Vercel Serverless 冷启动与 4.5 MB 载荷硬限** | 每次冷启动需挂载 54.2 MB SQLite 函数包（解压包约 55 MB，冷启动约 1.0–2.8s）；单个响应体硬限 **4.5 MB**（虽然已通过 `limit <= 100` 堵住此前 32 MB 漏洞，但未来若支持大批量整卷/题库导出仍受限于 4.5 MB）。 | 长时间无人访问后的首次检索偏慢；无法通过 API 一次性返回超大数据集。 |

---

## 3. 四套 `$0` 免费托管与国内加速方案详解

---

### 方案 A（零成本极速优化）：保留 Vercel + 拆分轻量图床仓（Release Tag）+ 多 CDN 回退 + 前端依赖本地化

> **核心思路**：不更换 Vercel 主站，以**最小改动（半天内落地）**一举解决 jsDelivr 50 MB 限额、`@main` 缓存漂移、以及国内 Tailwind/KaTeX/Lucide 外链阻塞三大痛点。

#### 关键设计
1. **独立轻量静态资源仓 + WebP/PNG 压缩（`< 50 MB`）**：
   - 新建公开仓库 `CrazyRock114/gaokaoMath-assets`，**仅存放 `img/`（4,347 张图）**，彻底剥离 503 MB PDF 与 33 MB 源码/治理数据。
   - 数学试卷插图多为黑白线条几何图与函数坐标系，使用无损/近无损压缩（`cwebp -q 82` 或 `pngquant --quality=70-85` + `oxipng -o 4`）可将 134.2 MB 压缩至 **~35–48 MB**，**整仓严格控制在 jsDelivr 50 MB 安全线以内**！
   - 若需 100% 保留原始 PNG 文件名与无损画质，可按年份拆分为 2 个轻量仓（如 `assets-classic` 1952–2012 与 `assets-modern` 2013–2026，各 < 50 MB，配合优化压缩）。
   - 每次更新资源打不可变语义化标签（如 `v1.0.0`），永远不在生产引用 `@main`。
2. **前端多 CDN 节点自动故障转移（Client-Side Fallback）**：
   - 将图片默认指向国内延迟更优的 `fastly.jsdelivr.net`，在 `<img>` 的 `onerror` 回调中按序降级：`fastly.jsdelivr.net` $\to$ `gcore.jsdelivr.net` $\to$ `cdn.jsdelivr.net` $\to$ Vercel `/img/` 代理（或 `raw.githubusercontent.com`）。
3. **第三方 JS/CSS 依赖全量本地化（`public/vendor/`，总计 ~1.2 MB）**：
   - 用 Tailwind CLI 构建生产级按需裁剪 CSS（`public/vendor/tailwind.min.css`，仅 **~35–55 KB**，彻底告别渲染阻塞的 `cdn.tailwindcss.com`）。
   - 将 **KaTeX v0.16.11**（JS + CSS + 精简 `.woff2` 字体 ~550 KB）、**Chart.js v4.4.0**（~205 KB）、**Lucide v0.460.0**（~150 KB）直接打包进 `public/vendor/`，随 Vercel Edge CDN 与主站同源分发，**彻底消灭 `unpkg.com` 和 `cdn.tailwindcss.com` 在国内的阻塞**。

#### 落地步骤
```bash
# 1. 在新仓 gaokaoMath-assets 中批量优化 PNG（保持同名，体积下降 ~65%-70%）
mkdir -p /tmp/gaokaoMath-assets/img
cp -R latex_source/img/* /tmp/gaokaoMath-assets/img/
find /tmp/gaokaoMath-assets/img -name '*.png' -print0 \
  | xargs -0 -P 8 -I {} pngquant --force --ext .png --quality=75-90 --skip-if-larger {}
du -sh /tmp/gaokaoMath-assets/img   # 目标：< 48 MB

# 2. 推送并打固定 Release Tag
cd /tmp/gaokaoMath-assets
git init && git add . && git commit -m "Release v1.0.0: 4,347 optimized math figures"
git tag v1.0.0 && git push origin main --tags
```

```json
// vercel.json（绑定不可变 Release Tag，彻底告别 @main）
{
  "version": 2,
  "rewrites": [
    {
      "source": "/img/(.*)",
      "destination": "https://fastly.jsdelivr.net/gh/CrazyRock114/gaokaoMath-assets@v1.0.0/img/$1"
    },
    {
      "source": "/api/(.*)",
      "destination": "/api/index.py?__route__=$1"
    }
  ]
}
```

```javascript
// 前端图片多 CDN 故障回退示例（public/app.js）
const IMG_CDN_BASES = [
  'https://fastly.jsdelivr.net/gh/CrazyRock114/gaokaoMath-assets@v1.0.0/img/',
  'https://gcore.jsdelivr.net/gh/CrazyRock114/gaokaoMath-assets@v1.0.0/img/',
  'https://cdn.jsdelivr.net/gh/CrazyRock114/gaokaoMath-assets@v1.0.0/img/',
  '/img/'
];
function handleImgFallback(imgEl, relPath) {
  const idx = Number(imgEl.dataset.cdnIdx || 0) + 1;
  if (idx < IMG_CDN_BASES.length) {
    imgEl.dataset.cdnIdx = String(idx);
    imgEl.src = IMG_CDN_BASES[idx] + relPath;
  }
}
```

- **免费额度**：GitHub 公开仓免费 + jsDelivr 不限流量免费 + Vercel Hobby 100 GB/月。
- **优点**：**零美元（无需绑卡、无需买域名即可先改完）**、改动量最小、立竿见影解决 50 MB 限额和外链 CSS/JS 白屏。
- **局限**：仍依赖 Vercel 默认域名（国内稳定访问仍强烈建议绑定一个自有域名）；仍存在 Python Serverless 冷启动。

---

### 方案 B（工业级推荐）：Cloudflare R2 永久免费对象存储 + 自定义域名 CDN（可托管全部图片与 777 份 PDF）

> **核心思路**：使用 **Cloudflare R2** 替代 GitHub + jsDelivr 作为专业对象存储与图床。R2 最大杀手锏是 **永久 `$0` 出站流量费（Zero Egress Fees）**，彻底消除高并发刷图/下载 PDF 产生天价账单的风险。

#### 免费额度与本仓库占用测算
| 指标 | Cloudflare R2 永久免费额度 | GaokaoMath 实际占用 | 占用率 |
| :--- | :---: | :---: | :---: |
| **存储空间** | **10 GB / 月** | 4,347 张原图 **0.134 GB**（若连同 777 份官方 PDF + 54.2 MB DB 全量上云：**~0.69 GB**） | **1.3% ～ 6.9%** |
| **Class B 读操作（GET/HEAD）** | **1,000 万次 / 月** | 配合自定义域名 Cloudflare CDN 缓存，边缘命中**不计入 R2 读次数**，实际可支撑 **数百万～千万级 PV/月** | **< 1%** |
| **Class A 写操作（PUT/LIST）** | **100 万次 / 月** | 全量首次上传 4,347 图 + 777 PDF ≈ **5,124 次** | **0.5%** |
| **出站流量费（Egress）** | **永久 `$0`（无限）** | 无论图片还是 502 MB 历年真题 PDF 下载均为 `$0` | **0 风险** |

#### 架构组合
- **静态资源 & PDF 下载**：Cloudflare R2 存储桶 `gaokao-math-assets`，绑定自定义子域名 `assets.yourdomain.com`，通过 Cloudflare Cache Rules 设置 `Cache-Control: public, max-age=31536000, immutable`（按版本前缀 `/v1/img/...` 隔离）。
- **Web 主站与 API**：
  - *轻迁移模式*：保留现有 **Vercel** 跑 `public/` + `api/index.py`（仅改 `vercel.json` 和前端 `IMG_BASE` 指向 `https://assets.yourdomain.com/v1/img/`）；
  - *全 Cloudflare 模式*：静态前端放 **Cloudflare Pages**（无限免费带宽 + 无限静态请求），API 保持在 Vercel 或结合方案 C 彻底零后端。

#### 落地步骤
```bash
# 1. 在 Cloudflare Dashboard 开通 R2（需绑定信用卡验证，免费额度内账单严格为 $0），创建 Bucket: gaokao-math-assets
# 2. 使用 rclone 一次性并发同步图片（及可选 PDF）到 R2（支持 S3 协议）
rclone config create cf-r2 s3 \
  provider=Cloudflare \
  access_key_id=<R2_ACCESS_KEY> \
  secret_access_key=<R2_SECRET_KEY> \
  endpoint=https://<ACCOUNT_ID>.r2.cloudflarestorage.com

# 同步图片（保留原始大小写路径，设置 1 年强缓存头）
rclone sync latex_source/img cf-r2:gaokao-math-assets/v1/img \
  --transfers 32 --header-upload "Cache-Control: public, max-age=31536000, immutable"

# （可选）同步 777 份官方 PDF，解锁站点“原卷 PDF 预览/下载”能力！
rclone sync 普通高考 cf-r2:gaokao-math-assets/v1/pdf/regular --transfers 16
rclone sync 春季高考 cf-r2:gaokao-math-assets/v1/pdf/spring --transfers 16

# 3. 在 Cloudflare R2 -> Settings -> Custom Domains 绑定 assets.yourdomain.com
```

- **国内可达性**：Cloudflare 免费版不分配中国大陆境内节点（经香港/新加坡/日本/美西边缘回源），在绑定自定义域名后，国内三大运营商平均延迟约 **120–300ms**，**远比 `vercel.app` 和 `cdn.jsdelivr.net` 稳定**，且完全免 ICP 备案。
- **优点**：一劳永逸解决图床大小限制、缓存控制与 PDF 原卷分发；零流量费防刷；甚至可借此把原本未暴露的 **777 份官方 PDF 原卷** 零成本开放给师生下载核验。
- **局限**：开通 R2 需绑定支持外币的信用卡/PayPal（仅防滥用验证）；获得最佳体验需要一个自定义域名（年费约 $5–$10，如 Cloudflare Registrar 成本价 `.org`/`.com` 或低价 `.xyz`）。

---

### 方案 C（100% 无服务器零后端）：纯静态托管 + 浏览器端 SQLite WASM（`sql.js-httpvfs`）

> **核心思路**：GaokaoMath 的 **54.2 MB** `gaokao_math.db` 是**纯只读静态数据库**。利用 `sql.js-httpvfs`（或 `wa-sqlite` HTTP VFS），浏览器通过标准 **HTTP Range 请求（`206 Partial Content`）** 直接按需读取 SQLite B-Tree 索引页——**无需任何 Python 服务器或 Serverless 函数！**

#### 工作原理与性能实测推算
```mermaid
flowchart LR
    Browser["浏览器 (public/ + sql.js-httpvfs WASM)"]
    Index["HTTP Range 请求 (4KB–64KB B-Tree 索引页)"]
    Static["静态托管 / R2 (Cloudflare Pages / GitHub Pages / EdgeOne)"]
    DB["gaokao_math.db (54.2 MB, 分片 6×10MB + FTS5 + 联合索引)"]

    Browser -->|"Range: bytes=40960-57343"| Static
    Static -->|"206 Partial Content (~50KB)"| Browser
    Static --- DB
```

- **单次查询实际下载量极小**：由于新架构已在 `gaokao_math.db` 上建立 `(paper_id, question_number)`、`(year, track, primary_category, difficulty)` 联合索引及外部内容 `questions_fts` (FTS5) 全文索引：
  - 按条件筛选 20 道题：仅需读取 **40 KB – 150 KB**（而非整库 54.2 MB！）；
  - 打开整套试卷（19–22 题）：约 **60 KB – 120 KB**；
  - FTS5 关键词检索：约 **80 KB – 300 KB**；
  - 首次加载 WASM 引擎本体：gzip 后仅 **~380 KB**（浏览器永久缓存）。
- **零后端红利**：
  - **彻底消灭 Serverless 冷启动**（查询延时稳定在 30–120ms）；
  - **彻底摆脱 Vercel 4.5 MB API 响应限额与 10 万次函数调用上限**；
  - **可一键镜像部署到任意纯静态托管**：Cloudflare Pages（无限流量）、GitHub Pages（完全免费）、Tencent EdgeOne Pages、Netlify，甚至打包成一个离线的本地文件夹直接用静态 HTTP Server 打开！

#### 落地前提与关键工程要点
1. **数据库静态优化（构建阶段一次性完成）**：
   ```sql
   PRAGMA journal_mode = DELETE;
   PRAGMA page_size = 4096;  -- 或 1024 进一步减少小查询单页拉取量
   VACUUM;
   ANALYZE;
   ```
2. **分片发布兼容 GitHub Pages / 静态主机单文件限制**：
   使用 `sql.js-httpvfs` 提供的 `create_db.sh` 将 54.2 MB DB 切分为 6 个 10 MB 静态分片 + `config.json`（总计仍是 54.2 MB，支持 HTTP Range 的任意静态主机或 R2 均可直接承载）。
3. **逻辑迁移**：将现有 `gaokao_core/composer.py`（约 250 行纯组合抽样逻辑）等价移植为前端 `public/composer-engine.js`，直接在浏览器内存查询 SQLite 即可完成 5 种组卷模板，无需发 POST 请求。
4. **必须规避的坑**：静态主机必须返回 `Accept-Ranges: bytes` 且对 `.db` 分片**禁用 gzip 透明压缩**（否则字节偏移错乱）；禁用无索引全表 `LIKE '%keyword%'` 扫描，严格走 `questions_fts` (FTS5)。

- **免费额度**：Cloudflare Pages 无限静态带宽 + 无限请求（或 R2 托管分片 DB + GitHub Pages 托管页面），真正意义上的 **永久 `$0` + 零计算配额天花板**。
- **优点**：架构最优雅、无冷启动、无函数调用限额、可同时部署多个镜像站点（主站 Cloudflare Pages + 国内 EdgeOne 镜像 + GitHub Pages 备用）。
- **局限**：迁移工程量中等（需将约 400 行 Python 检索/组卷逻辑用 JS 重写并适配 WASM worker）；弱网首次打开需额外加载 ~380 KB WASM 引擎。

---

### 方案 D（中国大陆直连极速体验）：国内云免费额度（EdgeOne Pages / 阿里云 ESA / 七牛云）

> **核心思路**：若目标用户以**中国大陆高中师生与教研员**为主，追求 **< 50ms 毫秒级国内直连加载**，可结合国内大厂边缘计算与对象存储免费额度。

#### 主流国内免费资源与真实限制（透明说明）

| 服务商 / 产品 | 免费额度（以官方最新公示为准） | 国内节点速度 | 是否要求 ICP 备案 | 适用本项目的角色 |
| :--- | :--- | :---: | :---: | :--- |
| **腾讯云 EdgeOne Pages** | 免费版支持 Git 自动部署纯静态站点 + 边缘函数；支持国内/全球两套加速区 | 国内区 **20–60ms**；全球区 100–250ms | **国内加速区必须 ICP 备案**；全球区免备案 | 托管前端静态页（若配合方案 C SQLite WASM，整站直接零成本国内秒开！） |
| **阿里云 ESA（Edge Security Acceleration）Pages / 免费套餐** | 提供基础免费静态托管与边缘函数额度 | 国内区 **20–60ms** | **国内节点必须 ICP 备案** | 同上，适合已有阿里云备案域名的团队 |
| **七牛云 Kodo 对象存储** | 实名认证后永久免费：**10 GB 标准存储** + **10 GB/月 HTTP 下载流量**（HTTPS 流量另计，测试域名限 30 天） | **20–50ms** | **绑定自定义域名必须 ICP 备案** | 托管 134.2 MB 题目插图（空间仅占 1.3%）；但需注意 10 GB/月免费流量上限，高并发需开启防盗链并设流量封顶 |
| **多吉云 / 又拍云联盟** | 又拍云联盟（挂 Logo）赠 **10 GB 存储 + 15 GB/月 HTTPS 流量** | **20–50ms** | **必须 ICP 备案** | 个人公益教育项目低成本 HTTPS 图床补充 |

#### 关于中国大陆 ICP 备案的务实说明
- **合规硬约束**：根据工信部法规，任何指向**中国大陆境内 CDN 边缘节点或对象存储加速节点**的自定义域名，**均必须先完成 ICP 备案**（个人非经营性备案本身**免费**，通过腾讯云/阿里云提交身份证与已注册域名，通常 **7–20 个工作日** 下号）。
- **无备案时的最优国内可达方案**：如果不方便备案，**切勿使用国内需要备案的免费存储测试域名**（会 30 天过期失效），而应采用 **方案 A（前端依赖全量本地化到 `public/vendor/`）+ 方案 B（Cloudflare R2 + 自定义域名）** 或 **腾讯云 EdgeOne Pages 全球区（香港/新加坡边缘）**，在国内通常能达到 **100–250ms** 稳定直连且无需备案。

---

## 4. 全方案横向决策矩阵

| 维度 | 基线：Vercel + jsDelivr(`@main`) | 方案 A：Vercel + 独立轻量图仓(`@tag`) + 本地化依赖 | 方案 B：Cloudflare R2 图床 + 自定义域名 | 方案 C：静态托管 + SQLite WASM (`httpvfs`) | 方案 D：国内云 EdgeOne / 七牛云（需备案） |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **月度运行成本** | **$0** | **$0** | **$0**（域名另计 ~$6/年） | **$0** | **$0**（域名 ~$6/年，限流防超额） |
| **免费存储 / 流量上限** | 100 GB 流量 / jsDelivr 50 MB 仓隐性上限 | 100 GB 流量 / 图仓 <50 MB 永久合规 | **10 GB 存储 + 无限 `$0` 流量 + 1000 万读/月** | **无限静态流量**（Cloudflare Pages） | 10–15 GB 免费流量（超额需封顶） |
| **中国大陆加载体验** | 较差（Tailwind/unpkg 超时、`vercel.app` 受阻） | 中等（依赖本地化消白屏，多 CDN 降级） | **良好**（120–300ms，稳定不丢包） | **极佳**（无冷启动，配合国内外双镜像） | **顶级（20–60ms 国内直连）** |
| **是否需要 ICP 备案** | 否 | 否 | 否 | 否（海外区）/ 是（国内区） | **是（大陆节点必选）** |
| **能否同时托管 777 份 PDF** | 否（太重） | 否（会破 50 MB） | **能（仅占 6.9% 免费空间，零流量费）** | **能（配合 R2）** | 谨慎（PDF 下载易超 10 GB 免费流量） |
| **冷启动 / 4.5 MB API 限制** | 有 | 有 | 保留 Vercel API 时有；配方案 C 时**无** | **彻底消除** | 配方案 C 时**彻底消除** |
| **改造工作量** | 0（现状） | **极低（2–4 小时）** | **低（半天）** | **中（2–3 天）** | **低～中（含 1–3 周备案周期）** |
| **推荐指数** | 基线兜底 | ⭐⭐⭐⭐（立刻必做） | ⭐⭐⭐⭐⭐（长期主推图床） | ⭐⭐⭐⭐⭐（终极零后端形态） | ⭐⭐⭐⭐（面向国内学校正式上线） |

---

## 5. 推荐的分阶段演进路线（从今日基线零风险平滑升级）

```mermaid
flowchart LR
    S0["Stage 0 (今日基线)<br/>Vercel + jsDelivr@main"]
    S1["Stage 1 (本周 · 2-4h · $0)<br/>前端依赖本地化 + 拆分<50MB图仓@v1.0.0 + 多CDN回退"]
    S2["Stage 2 (中期 · 半天 · $0流量费)<br/>图片+777份PDF迁入 Cloudflare R2 + 自定义域名"]
    S3["Stage 3 (终极零成本 · 2-3天)<br/>SQLite WASM httpvfs 纯静态化 + 双镜像 (CF Pages / EdgeOne)"]

    S0 --> S1 --> S2 --> S3
```

1. **Stage 1（立刻执行，零费用、零外部依赖风险）**：
   - 将 Tailwind（编译裁剪 CSS）、KaTeX、Chart.js、Lucide 全部 vendoring 至 `public/vendor/`（~1.2 MB），**一步根治国内白屏与样式错乱**；
   - 将 `latex_source/img/` 压缩至 < 48 MB 拆入独立仓 `gaokaoMath-assets` 并打 `@v1.0.0` Tag，配合 `fastly -> gcore -> cdn -> /img` 回退链，**彻底规避 jsDelivr 50 MB 爆雷与 `@main` 脏缓存**；
   - 保持当前 Vercel 免费部署流程 100% 兼容不变。
2. **Stage 2（用户量增长或开放原卷 PDF 下载时）**：
   - 启用 **Cloudflare R2**（免费 10 GB + 永久零流量费）托管全部 4,347 张高清晰原图与 777 份官方 PDF，并绑定自定义域名，同时解决 `vercel.app` 国内访问障碍。
3. **Stage 3（迈向永久零维护、高并发免费公益平台）**：
   - 将只读查询与组卷迁移至 **`sql.js-httpvfs` 浏览器端 SQLite WASM**，实现 **100% 纯静态部署**：海外主站托管于 Cloudflare Pages，若有已备案域名则一键镜像至腾讯云 EdgeOne Pages 国内区，彻底实现 **0 后端、0 冷启动、0 流量费、全国秒开**。
