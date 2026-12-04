# GaokaoMath 长期重构与性能优化路线图 (`LONG_TERM_OPTIMIZATION_ROADMAP.md`)

**仓库路径**：`/Users/paulrock/Antigravity/GaokaoMath`  
**文档定位**：Milestone 3 架构耦合度评估、已落地性能优化（Before/After 实证对比）及 P0/P1/P2 长期演进路线图  
**运行基线**：Python `3.12.16`（零第三方运行时依赖，纯标准库）、Node.js `v24.19.0`（开发/CI 工具链与 `katex@0.16.11`）、SQLite 3（`PRAGMA journal_mode = DELETE`，`?mode=ro&immutable=1`）、Vanilla HTML/CSS/JS（`public/`）  
**约束前提（R4）**：所有已落地及规划中的重构与性能优化均严格遵守 `SPEC.md` §2 定义的 **R4 兼容性与技术栈契约**——HTTP `/api/*` 路由/状态码/响应结构不变、`gaokao_math.db` 核心表结构与只读不可变模式不变、Vercel Serverless 部署边界（`api/index.py`、`vercel.json`、`.vercelignore` `< 250 MB`）不变、零外部 Python/前端构建运行时依赖不变。

---

## 1. 高耦合模块识别与静态耦合矩阵（Before vs After M3 Phase 1）

通过静态抽象语法树与源码扫描器（`scripts/benchmark_suite.py --coupling`，对 Python 使用 `ast` 分析，对 JavaScript 使用词法/结构扫描），在 M3 Phase 1 优化前后分别提取各核心模块的**行数（代码行）**、**函数/类数量**、**最大函数长度**、**扇入/扇出（Fan-In / Fan-Out）**、**测试扇入**及**全局可变状态 / DOM 耦合度**。

### 1.1 Python 模块静态耦合矩阵（Before vs After）

| 模块路径 | Before 行数 (代码) | After 行数 (代码) | 函数 / 类 (Before → After) | 最大函数行数 (Before → After) | Fan-In / Fan-Out (After) | 测试 Fan-In | 全局可变符号 (After) | 架构角色与状态 |
| :--- | ---: | ---: | :---: | :--- | :---: | ---: | ---: | :--- |
| `api/index.py` | 26 (16) | 26 (16) | 0/1 → 0/1 | 0 (`-`) → 0 (`-`) | 0 / 1 | 1 | 0 | Vercel Serverless API-only 入口（无静态暴露） |
| `server.py` | 933 (789) | 971 (821) | 42/4 → 45/4 | 51 (`serve_file`) → 51 (`serve_file`) | 2 / 3 | 3 | 6 | HTTP/静态双模服务；已消除导入期 `_build_case_map` I/O |
| `gaokao_core/__init__.py` | 82 (77) | 82 (77) | 0/0 → 0/0 | 0 (`-`) → 0 (`-`) | 0 / 4 | 0 | 1 | 核心包聚合导出边界 |
| `gaokao_core/db.py` | 139 (114) | 139 (114) | 5/0 → 5/0 | 38 (`get_schema_info`) → 38 (`get_schema_info`) | 6 / 0 | 3 | 2 | 只读连接工厂与 Schema 缓存（零内部依赖） |
| `gaokao_core/serializer.py` | 694 (601) | 694 (601) | 26/0 → 26/0 | 122 (`render_paper_markdown`) → 122 (`render_paper_markdown`) | 6 / 0 | 3 | 1 | 零依赖序列化、指纹归一化与 Markdown 渲染 |
| `gaokao_core/repository.py` | 808 (685) | 819 (694) | 19/2 → 19/2 | 140 (`search_questions`) → 140 (`search_questions`) | 7 / 2 | 2 | 5 | 核心只读查询仓储（最高 Fan-In 核心依赖） |
| `gaokao_core/composer.py` | 638 (528) | 694 (578) | 17/1 → 19/1 | 123 (`_compose_topic_drill`) → 124 (`_compose_topic_drill`) | 4 / 3 | 2 | 2 | 5 预设智能组卷引擎；新增轻量筛选与批量水合 |
| `scripts/build_pipeline.py` | **2678 (2273)** | **297 (263)** | **46/0 → 6/0** | **317 (`clean_latex`) → 54 (`run_pipeline`)** | 3 / 3 | 1 | 1 | **已解耦**：瘦身为三阶段编排器并全量重导出 `__all__` |
| `scripts/pipeline/__init__.py` | *不存在* | 136 (130) | `-` → 0/0 | `-` → 0 (`-`) | 0 / 3 | 0 | 1 | 新增 ETL 子包统一导出层 |
| `scripts/pipeline/latex_cleaner.py` | *不存在* | 1802 (1520) | `-` → 35/0 | `-` → 317 (`clean_latex`) | 3 / 2 | 0 | 3 | Stage 1 LaTeX 清洗、宏展开、分类与难度评分 |
| `scripts/pipeline/overrides.py` | *不存在* | 360 (314) | `-` → 5/0 | `-` → 249 (`stage2_apply_overlays`) | 3 / 2 | 0 | 0 | Stage 2 四层声明式 JSON 覆写与子标签不变量 |
| `scripts/pipeline/sqlite_analytics.py` | *不存在* | 479 (408) | `-` → 4/0 | `-` → 280 (`generate_analytics_and_catalog_from_db`) | 2 / 2 | 0 | 0 | Stage 3 原子化 SQLite 构建与单趟分析 JSON 生成 |
| `scripts/build_question_bank.py` | 23 (14) | 23 (14) | 0/0 → 0/0 | 0 (`-`) → 0 (`-`) | 0 / 1 | 0 | 0 | 向后兼容 CLI 包装器 |
| `scripts/update_analysis_data.py` | 60 (48) | 60 (48) | 2/0 → 2/0 | 14 (`build_parser`) → 14 (`build_parser`) | 0 / 1 | 0 | 0 | `--analytics-only` 向后兼容包装器 |
| `scripts/gaokao_cli.py` | 442 (379) | 442 (379) | 13/0 → 13/0 | 73 (`build_parser`) → 73 (`build_parser`) | 0 / 4 | 0 | 0 | 同源只读 CLI 工具 |
| `scripts/generate_analysis_report.py` | 1045 (945) | 1045 (945) | 13/0 → 13/0 | **403 (`collect_db_metrics`)** → **403 (`collect_db_metrics`)** | 0 / 0 | 1 | 1 | **待治理热点**：全库指标聚合函数长达 403 行（P0 目标） |
| `scripts/benchmark_suite.py` | 1444 (1264) | 1461 (1281) | 32/1 → 32/1 | 243 (`_analyze_js_file`) → 243 (`_analyze_js_file`) | 0 / 5 | 0 | 0 | M3 只读静态耦合分析与基准测试套件 |

### 1.2 JavaScript 模块静态耦合矩阵（Before vs After）

| 文件路径 | Before 行数 (代码) | After 行数 (代码) | 函数数 (Before → After) | 最大函数行数 (Before → After) | 全局可变状态 | `state.*` 引用 | DOM ID 查找 (`getElementById`) | 测试接缝 (`Test Seams`) |
| :--- | ---: | ---: | :---: | :--- | ---: | ---: | ---: | :--- |
| `public/app.js` | 5666 (5023) | 5680 (5010) | 204 → **218** | **245 (`setupGlobalDelegation`)** → **133 (`hydrateDropdownsFromMetadata`)** | 51 → 62 | 301 → 301 | 168 → 166 | `CURATED_MOTHER_QUESTIONS`, `module.exports`, `window.GaokaoMathApp` |
| `scripts/audit_katex.mjs` | 733 (635) | 733 (635) | 36 → 36 | 278 (`main`) → 278 (`main`) | 13 → 13 | 0 | 0 | `module.exports`, `window.GaokaoMathApp` |

### 1.3 跨层耦合与高内聚缺陷演变（Before → After）

| 发现编号 | 严重度 | 涉及位置 | M3 Before 问题 | M3 Phase 1 处置状态 |
| :--- | :---: | :--- | :--- | :--- |
| `COUPLE-01` | medium | `server.py` / `api/index.py` | 模块导入期立即执行 `_build_case_map(IMG_DIR & IMG_REPAINT_DIR)`，导致只读 API 的 Serverless 入口也遍历 4,667 个图片文件。 | **已消除**：改造为线程安全按需懒加载 + `__getattr__` 兼容接口，冷启动遍历文件数为 `0`。 |
| `GOD-01` | medium | `scripts/build_pipeline.py` | 2,678 行单文件混合 Stage 1 LaTeX 解析、Stage 2 覆写、Stage 3 SQLite/JSON 构建，最大函数 `clean_latex` 317 行。 | **已消除**：拆分为 `scripts/pipeline/{latex_cleaner,overrides,sqlite_analytics}.py`，主控脚本降至 297 行（最大函数 54 行）。 |
| `GOD-02` | medium | `public/app.js` | 5,680 行单文件 IIFE 控制器通过全局 `state`（301 次引用）和 166 次直接 `getElementById` 耦合 6 个页签；`setupGlobalDelegation` 原为 245 行巨型条件分支。 | **部分缓解（剩余 P0）**：`setupGlobalDelegation` 已声明式解耦至三张分发表，最大函数长度降幅达 **45.7%**（245→133 行）；文件级多模块拆分列入 **P0**。 |
| `DUP-01` | low | `public/app.js` ↔ `gaokao_core/repository.py` | 降级兜底常量（`DEFAULT_PROVINCES`/`TRACKS`/`CATEGORIES`）在前后端镜像维护。 | **保留（离线容错）**：正常启动由 `/api/catalog` 覆盖，P0/P1 可评估构建期同步校验。 |
| `DUP-02` | low | `scripts/audit_katex.mjs` ↔ `tests/test_frontend_rendering.py` | `extractArrayLiteral` JS 数组提取逻辑在两个工具文件中各维护一份。 | **延后至 P1**：随 `CURATED_MOTHER_QUESTIONS` 数据外置一并消除。 |
| `SEAM-01` | info | `public/app.js` 测试接缝 | `const CURATED_MOTHER_QUESTIONS = [...]` 字面量被 `audit_katex.mjs`、`test_frontend_rendering.py`、`verify_audit_remediations.py` 3 个脚本静态抽取。 | **契约保持（延后至 P1）**：M3 阶段严格保留该接缝以确保 0 破坏性；P1 统一抽离为共享 JSON 数据源。 |

---

## 2. 已实施的 M3 重构与性能优化及实证对比（Before vs After Verified）

### 2.1 四项核心重构与优化实施详情

1. **Lazy 线程安全 `IMAGE_CASE_MAP` 初始化与 Serverless 冷启动优化（`server.py`、`api/index.py`）**
   - **优化前缺陷**：`server.py` 在模块顶层直接执行 `IMAGE_CASE_MAP = _build_case_map(IMG_DIR)` 与 `IMAGE_REPAINT_CASE_MAP = _build_case_map(IMG_REPAINT_DIR)`。由于 `api/index.py` 导入 `server.GaokaoAPIHandler`，Vercel Serverless 冷启动时即使永不提供本地静态图片服务，也必须执行 `os.walk` 遍历 `4,347 + 320 = 4,667` 个文件条目。
   - **实施改动**：`server.py:111-145` 引入 `_IMAGE_CASE_MAP_LOCK = threading.Lock()`、双检锁懒加载函数 `get_image_case_map()` / `get_image_repaint_case_map()`，并在 `GaokaoMathHandler._handle_image_route()`（`server.py:799-803`）按需调用；同时通过 PEP 562 模块级 `__getattr__("IMAGE_CASE_MAP" / "IMAGE_REPAINT_CASE_MAP")` 保持既有测试与外部调用方访问 `server.IMAGE_CASE_MAP` 的 100% 向后兼容。
   - **实证收益**：`cold_start: import api.index (subprocess)` 中位耗时从 **`55.916 ms` 降至 `30.665 ms`（提速 `1.82x` / `-45.2%`）**，吞吐量从 `17.88` 提升至 `32.68 ops/s`，峰值 `tracemalloc` 内存下降 **`12.5%`**（`6346.45 KB → 5555.64 KB`），导入期磁盘遍历条目数降为 **`0`**。

2. **`get_similar_question()` 与 `compose_paper()` 轻量列投影筛选 + 批量水合（`gaokao_core/repository.py`、`gaokao_core/composer.py`）**
   - **优化前缺陷**：`get_similar_question()` 每层降级查询均拉取全表 23 列（含大体积 JSON 字段 `options_json`、`subtags_json`、`methods_json`、`adaptation_json`、`images_json`），在 Python 端过滤指纹与质量后仅取 1 题；`compose_paper()`（`new_gaokao_standard`、`timed_objective`、`high_order_focus`、`topic_drill`）在组卷前对数千道候选池全量查询 23 列后再抽样 6–19 题。
   - **实施改动**：
     - `gaokao_core/repository.py:731, 791-817` 定义轻量筛选列 `_SIMILAR_SCREENING_COLUMNS = "uid, year, section, body, answer, solution"`，在各降级层级严格保持 `ORDER BY uid ASC` 与 `seed` 确定性抽样，仅对最终选中的单一 `uid` 回查 `question_select_sql(schema)` 完整列并序列化。
     - `gaokao_core/composer.py:189-264` 新增 `_SCREENING_BASE_COLUMNS`、`_screening_select_sql()`、`_fetch_modern_pool()` 及 `_hydrate_selected_rows()`（通过单次 `SELECT ... FROM questions WHERE uid IN (...)` 批量水合最终选中的 6–19 道试题并保持抽样顺序）。
   - **实证收益**：
     - `get_similar_question`：四个样本分支中位耗时全面下降（`tier1_single` **`-18.0%` / `1.22x`**，`tier3_fallback` **`-25.5%` / `1.34x`**）；峰值 `tracemalloc` 内存大幅削减 **`23.9% ~ 69.3%`**（`tier1_single`: `1887.09 KB → 579.24 KB`；`HTTP GET /api/question/similar`: `1901.30 KB → 592.78 KB`，`-68.8%` 且延迟 `-17.5%`）。
     - `compose_paper`：峰值 `tracemalloc` 内存降低 **`20.2% ~ 35.5%`**（`new_gaokao_standard`: `3358.00 KB → 2347.61 KB`，`-30.1%`；`timed_objective`: `-35.5%`；`topic_drill`: `-33.5%`），延迟同步改善 `3.0% ~ 4.5%`，`HTTP POST /api/compose` 内存下降 **`30.0%`**。

3. **前端数学清洗/格式化热路径加速与全局事件委派声明式解耦（`public/app.js`）**
   - **优化前缺陷**：`formatMathHtml()` 每次调用均重复构造多项正则表达式、无条件生成随机 PUA 哨兵字符串与正则对象并强制经过 `sanitizeHtmlPure()` / `sanitizeHtmlViaDom()` 解析；`setupGlobalDelegation()` 将 50+ 个 `data-action` 处理逻辑硬编码在单个 245 行嵌套 `if/else` 函数内。
   - **实施改动**：
     - **热路径预编译与零哨兵快路径（`public/app.js:17-43, 164-291, 634-757`）**：将 14 个热路径正则及 `HTML_ESCAPE_MAP` 提升为模块级常量（`HTML_ESCAPE_CHECK_RE`、`MATH_ESCAPE_CHECK_RE`、`UNWRAP_BLOCK_*_RE`、`QUAD_PARENS_TEXT_RE` 等）并增加 `HIGHLIGHT_REGEX_CACHE`（上限 64）；`tokenizeMathSegments()` 采用双 `indexOf('$')`/`indexOf('\\')` 跳跃线性扫描替代逐字符检查；`sanitizeHtmlPure()` 优化为无正则分配的字符码点线性引号感知扫描器；`formatMathHtml()` 与 `sanitizeHtmlFragment()` 为“无数学定界符”及“非数学片段不含 `<`/实体”的绝大多数题干提供**零哨兵快路径（直接拼接格式化文本，完全跳过 PUA 哨兵构造与 HTML 解析器）**，同时保持与 XSS/HTML5 测试的 100% 语义等价。
     - **声明式事件委派拆分（`public/app.js:1687-1817`）**：抽离 `CLICK_ACTION_HANDLERS`、`CHANGE_ACTION_HANDLERS`、`INPUT_ACTION_HANDLERS` 三张 O(1) 哈希路由映射表，`setupGlobalDelegation()` 缩减为 26 行纯分发骨架，将 `public/app.js` 最大函数行数从 `245` 降至 `133`（`-45.7%`）。
   - **实证收益**：`Node formatMathHtml (2000 DB texts / pass)`（200 次预热 + 5 轮全样本扫描）中位耗时从 **`81.200 ms` 骤降至 `14.954 ms`（提速 `5.43x` / `-81.6%`）**，吞吐量从 `24,639.01` 跃升至 **`128,800.07 items/sec`**，Node `heapUsed` 内存占用从 `70,965.82 KB` 降至 **`14,605.57 KB`（`-79.4%`）**，`rss` 下降 **`47.9%`**（`148,976 KB → 77,568 KB`）。

4. **`scripts/build_pipeline.py` 模块化拆解与 `generate_analytics_and_catalog_from_db()` 单趟 SQL 聚合（`scripts/pipeline/`）**
   - **优化前缺陷**：2,678 行单体流水线混杂三阶段逻辑；`generate_analytics_and_catalog_from_db()` 对 `papers` 与 `questions` 执行多次重复全表扫描及 JSON 反复反序列化。
   - **实施改动**：
     - 拆分为职责正交的 `scripts/pipeline/latex_cleaner.py`（1,802 行）、`scripts/pipeline/overrides.py`（360 行）与 `scripts/pipeline/sqlite_analytics.py`（479 行），`scripts/build_pipeline.py` 保留全部 CLI 参数与 `__all__` 符号重导出（体积从 `118,052 B` 降至 `9,800 B`）。
     - `scripts/pipeline/sqlite_analytics.py:200-343` 将目录与分析统计重写为**单次 `papers` 扫描 + 单次流式遍历 `questions` 轻量元数据列**，辅以 `subtags_cache` 避免对相同 `subtags_json` 重复执行 `json.loads()`。
   - **实证收益**：`generate_analytics_and_catalog_from_db (tmp)` 中位耗时从 **`80.688 ms` 降至 `45.497 ms`（提速 `1.77x` / `-43.6%`）**，峰值 `tracemalloc` 内存下降 **`30.4%`**（`4527.00 KB → 3152.05 KB`）。

---

### 2.2 可复现基准测试命令与全量 Before vs After 对比表

#### 基准测试复现命令与环境口径

```bash
# 输出可读 Markdown 报告至标准输出
python3 scripts/benchmark_suite.py --format md

# 导出结构化 JSON 与 Markdown 基线文件（只读数据库 ?mode=ro&immutable=1 + TemporaryDirectory，不修改仓库数据）
python3 scripts/benchmark_suite.py --format json --out /tmp/gaokao_bench.json
python3 scripts/benchmark_suite.py --format md --out /tmp/gaokao_bench.md
```

- **测试条件**：空闲主机运行（无并行高负载任务），固定随机种子 `--seed 42`，Python `3.12.16` + Node.js `v24.19.0`。
- **数据来源**：下表严格取自同一基准套件在重构前（`M3_BEFORE_BASELINE.json`，UTC `2026-12-04T04:39:31Z`）与重构后（`M3_AFTER_BASELINE.json`，UTC `2026-12-04T04:46:18Z`）生成的全量 JSON 度量结果（同步生成的 `.md` 运行波动在 `< 2%` 以内）。

#### 全量基准测试 Before vs After 对比表

| 基准测试项 | Warmup / Iters | Before 中位 (ms) | After 中位 (ms) | 延迟变化 / 提速比 | Before → After p95 (ms) | Before → After 吞吐 (ops/s) | Before → After 内存 (KB)* | 内存变化 |
| :--- | :---: | ---: | ---: | :---: | :---: | :---: | :---: | ---: |
| `cold_start: import api.index (subprocess)` | 1 / 5 | 55.916 | **30.665** | **-45.2% (1.82x)** | 56.253 → 31.058 | 17.88 → 32.68 | 6346.45 → 5555.64 | **-12.5%** |
| `get_similar_question[tier1_single]` | 2 / 10 | 7.764 | **6.366** | **-18.0% (1.22x)** | 7.924 → 6.769 | 129.29 → 157.35 | 1887.09 → 579.24 | **-69.3%** |
| `get_similar_question[tier1_multi]` | 2 / 10 | 0.040 | **0.037** | **-7.5% (1.08x)** | 0.043 → 0.039 | 24653.40 → 26648.88 | 22.00 → 16.74 | **-23.9%** |
| `get_similar_question[tier1_essay]` | 2 / 10 | 7.880 | **7.382** | **-6.3% (1.07x)** | 8.006 → 7.663 | 128.01 → 135.54 | 1434.96 → 911.19 | **-36.5%** |
| `get_similar_question[tier3_fallback]` | 2 / 10 | 15.288 | **11.384** | **-25.5% (1.34x)** | 15.515 → 11.509 | 65.37 → 88.27 | 3528.84 → 2009.64 | **-43.1%** |
| `compose_paper[new_gaokao_standard]` | 1 / 5 | 18.452 | **17.662** | -4.3% (1.04x) | 18.514 → 17.823 | 54.28 → 56.66 | 3358.00 → 2347.61 | **-30.1%** |
| `compose_paper[high_order_focus]` | 1 / 5 | 5.917 | **5.741** | -3.0% (1.03x) | 6.267 → 5.901 | 168.46 → 173.77 | 1077.60 → 859.46 | **-20.2%** |
| `compose_paper[full_paper]` | 1 / 5 | 0.252 | 0.259 | +2.8% (0.97x) | 0.267 → 0.260 | 3902.18 → 3922.72 | 128.50 → 128.50 | 0.0% |
| `compose_paper[timed_objective]` | 1 / 5 | 11.397 | **10.881** | -4.5% (1.05x) | 11.514 → 10.978 | 87.77 → 92.87 | 2134.34 → 1376.21 | **-35.5%** |
| `compose_paper[topic_drill]` | 1 / 5 | 11.780 | **11.418** | -3.1% (1.03x) | 12.050 → 11.545 | 84.88 → 87.81 | 1679.14 → 1116.01 | **-33.5%** |
| `search_questions[keyword='导数']` | 2 / 10 | 22.225 | 22.393 | +0.8% (0.99x) | 22.428 → 22.688 | 44.95 → 44.62 | 162.28 → 161.28 | -0.6% |
| `search_questions[filtered]` | 2 / 15 | 0.352 | 0.354 | +0.6% (0.99x) | 0.389 → 0.477 | 2789.99 → 2639.92 | 162.53 → 162.53 | 0.0% |
| `search_questions[sorted_difficulty_desc]` | 2 / 15 | 13.319 | 13.155 | -1.2% (1.01x) | 14.357 → 13.346 | 74.47 → 76.21 | 193.98 → 195.54 | +0.8% |
| `get_paper_detail` | 2 / 20 | 0.236 | 0.239 | +1.3% (0.99x) | 0.241 → 0.254 | 4234.52 → 4150.64 | 125.76 → 125.76 | 0.0% |
| `get_catalog_metadata_from_db` | 2 / 10 | 1.420 | 1.418 | -0.1% (1.00x) | 1.561 → 1.463 | 693.26 → 702.53 | 10.03 → 10.15 | +1.2% |
| `generate_analytics_and_catalog_from_db (tmp)` | 1 / 3 | 80.688 | **45.497** | **-43.6% (1.77x)** | 80.967 → 45.637 | 12.40 → 21.98 | 4527.00 → 3152.05 | **-30.4%** |
| `HTTP GET /api/health` | 3 / 20 | 0.229 | 0.202 | -11.8% (1.13x) | 0.236 → 0.237 | 4378.29 → 4747.87 | 16.82 → 16.82 | 0.0% |
| `HTTP GET /api/stats (200)` | 2 / 20 | 0.102 | 0.100 | -2.0% (1.02x) | 0.115 → 0.104 | 9572.81 → 9977.76 | 71.04 → 71.04 | 0.0% |
| `HTTP GET /api/stats (304)` | 2 / 20 | 0.096 | 0.105 | +9.4% (0.91x) | 0.104 → 0.136 | 10248.51 → 9264.08 | 17.05 → 17.05 | 0.0% |
| `HTTP GET /api/catalog (200)` | 2 / 20 | 0.107 | 0.105 | -1.9% (1.02x) | 0.115 → 0.115 | 9252.85 → 9403.64 | 208.89 → 208.89 | 0.0% |
| `HTTP GET /api/catalog (304)` | 2 / 20 | 0.093 | 0.089 | -4.3% (1.04x) | 0.097 → 0.094 | 10683.54 → 11279.01 | 17.06 → 17.06 | 0.0% |
| `HTTP GET /api/questions?category=函数与导数&limit=20` | 2 / 15 | 1.169 | 1.158 | -0.9% (1.01x) | 1.382 → 1.372 | 831.51 → 836.04 | 346.92 → 346.92 | 0.0% |
| `HTTP GET /api/question/similar?uid=...&seed=42` | 2 / 10 | 8.421 | **6.951** | **-17.5% (1.21x)** | 9.605 → 7.195 | 116.19 → 144.08 | 1901.30 → 592.78 | **-68.8%** |
| `HTTP POST /api/compose (new_gaokao_standard)` | 1 / 5 | 19.437 | 19.191 | -1.3% (1.01x) | 19.652 → 20.496 | 51.50 → 51.57 | 3370.63 → 2360.50 | **-30.0%** |
| `Node formatMathHtml (2000 DB texts / pass)` | 200 / 5 | 81.200 | **14.954** | **-81.6% (5.43x)** | 86.614 → 17.640 | 24639.01 → 128800.07 items/s | 70965.82 → 14605.57 | **-79.4%** |
| `SQLite keyword probe: LIKE (5 terms batch)` | 1 / 5 | 170.706 | 171.071 | +0.2% (1.00x) | 173.173 → 171.642 | 5.83 → 5.85 | 2.81 → 2.81 | 0.0% |
| `SQLite keyword probe: FTS5 unicode61 MATCH (5 terms batch)` | 2 / 15 | 0.121 | 0.123 | +1.7% (0.98x) | 0.124 → 0.129 | 8226.12 → 8032.85 | 2.53 → 2.53 | 0.0% |

*\*注：Python 指标内存列为峰值 `tracemalloc`（KB）；Node 指标内存列为 `process.memoryUsage().heapUsed`（KB）。*

**SQLite 关键词探针补充实测（5 词批处理）**：`questions_fts` 当前使用 `unicode61` 分词器，5 词批量 `MATCH` 仅需 `0.123 ms`，比 `LIKE`（`171.071 ms`）快约 **1,390 倍**；但 `unicode61` 将无空格连续汉字视为整词，导致中文子串召回率极低（`导数` 3/509 = **0.59%**、`椭圆` 139/759 = **18.31%**、`概率` 5/763 = **0.66%**、`最大值` 4/1167 = **0.34%**；仅英文 `sin` 达 2643/2804 = **94.26%**），因此运行时保持转义 `LIKE` 是保障 100% 中文召回的必要权衡。

---

## 3. 优先级长期重构与性能优化路线图（P0 / P1 / P2）

以下所有长期演进项均须严格满足 **R4 契约边界**：`/api/*` 接口签名与错误码不变、SQLite 核心读库 `?mode=ro&immutable=1` 与 `journal_mode=DELETE` 不变、Vercel 部署包体积严格低于 `250 MB`、Python 后端保持零第三方运行时依赖、前端保持无需复杂打包器亦可直接运行的静态交付能力。

### 3.1 P0（近期 / Near-Term）：消除剩余单体热点与分页宽表扫描

| 优先级 | 目标模块与问题 | 具体改造方案 | R4 契约保持策略 | 预期量化收益与验收门槛 |
| :--- | :--- | :--- | :--- | :--- |
| **P0-1** | **`public/app.js` 多文件模块化拆分**（`GOD-02`：5,680 行、218 函数、301 次 `state.*` 引用、166 次 DOM ID 查询） | 1. 按职责拆分为 ES 模块或独立子脚本（如 `public/js/core/sanitizer.js`、`state.js`、`api.js`、`renderer.js`、`tabs/{papers,explorer,analytics,composer,adaptor,wrongbook}.js`），通过纯事件总线/上下文注入替代直接跨模块改写全局 `state`。<br>2. 提供零外部构建依赖的确定性拼接脚本（如 `scripts/bundle_frontend.py` 输出单文件 `public/app.js`）或原生 `<script type="module">` 方案（配合 Node `vm` / ESM 加载）。 | 优先保留 `<script defer src="/app.js">` 单请求加载、`window.GaokaoMathApp`、`module.exports` 及 `audit_katex.mjs` 兼容（直到 P1-3 完成数据外置）。 | 单模块行数降至 `< 800` 行；`hydrateDropdownsFromMetadata`（133 行）拆分为表驱动配置，单函数 `< 60` 行；`test_frontend_rendering.py` 与 `test_frontend_interactions.py` 100% 通过。 |
| **P0-2** | **`scripts/generate_analysis_report.py:collect_db_metrics` 拆解与单趟 SQL 合并**（403 行巨型函数、约 25 次独立 `cur.execute()`） | 1. 拆解为 `_collect_overview_and_images()`、`_collect_era_and_structure()`、`_collect_categories_and_pillars()`、`_collect_provincial_top12()`、`_collect_cited_questions()` 5 个单一职责函数。<br>2. 将第 112–148 行对 `questions` 表的 5 次独立 `COUNT(*)`/`SELECT` 合并为单趟流式扫描或单条条件聚合 SQL；将第 176–212 行（5 个年代）与第 418–438 行（6 个历史结构区间）的循环单点查询合并为单趟 `CASE WHEN` 分桶聚合。 | 保持 `--out` 原子写入与 `--strict-json-check` 退出码 `0/2` 契约不变，生成白皮书与现状字节级一致（`diff == 0`）。 | `collect_db_metrics` 最大函数行数从 `403` 降至 `< 90`；报告生成 DB 查询次数从 `~25` 次降至 `<= 6` 次；`test_pipeline_units.py` 与 `--strict-json-check` 通过。 |
| **P0-3** | **`gaokao_core/repository.py:search_questions` 投影分离与排序/计数优化**（140 行、`sorted_difficulty_desc` 耗时 `13.155 ms`） | 1. 先按过滤条件与 `ORDER BY` 仅查询 `(uid, COUNT(*) OVER() AS total_cnt)`（或保留轻量 `COUNT(*)` 配合仅取 `uid` 的覆盖排序查询），仅对当前页 `LIMIT <= 100` 命中的 `uid` 回查 23 列全字段（与 `get_similar_question`、`compose_paper` 同构）。<br>2. 在下一次 ETL 重建窗口评估补充 `idx_questions_diff_year ON questions(difficulty, year DESC, uid ASC)` 覆盖 `difficulty_desc`/`difficulty_asc` 排序（当前仅有 `(year, track, primary_category, difficulty)` 复合索引，按难度全局排序触发全表 16,273 行 `TEMP B-TREE` 排序）。 | 保持 `search_questions()` 返回结构、`total`/`limit`/`offset`/`questions` 字段、以及 `uid` 快捷路径与 `year_min > year_max` 返回空集语义 100% 不变。 | `search_questions[sorted_difficulty_desc]` 延迟由 `13.155 ms` 降至 `< 2.5 ms`（预期 `> 5x` 提速），大偏移翻页内存降低 `> 50%`。 |

---

### 3.2 P1（中期 / Mid-Term）：FTS5 中文检索迁移评估、压缩缓存与母题数据源统一

| 优先级 | 目标模块与问题 | 具体改造方案 | R4 契约保持策略 | 预期量化收益与体积/性能评估 |
| :--- | :--- | :--- | :--- | :--- |
| **P1-1** | **SQLite `questions_fts` 中文分词迁移与 Vercel 250 MB 包体积增长规划** | **分词器对比与迁移方案**：<br>- `unicode61`（现状）：`0.123 ms` 但中文子串召回 `0.34%–18.31%`，运行时被迫降级 `LIKE`（`171.071 ms` / 5 词）。<br>- `trigram`（SQLite >= 3.34 内置）：支持 >=3 字符中文/英文任意子串 100% 匹配，`repository.py` 已内置 `fts_tokenizer == "trigram"` 分支；但 **2 字高频词**（如 `导数`、`椭圆`、`概率`）长度 `< 3`，SQLite `trigram` 需自动退化为慢速扫描或辅助索引。<br>- **推荐混合方案**：在 `scripts/pipeline/sqlite_analytics.py` 构建期预计算 `CJK bigram` 分词辅助列/影子表（或保留 `trigram` 处理 `>=3` 字词 + 2 字高热词倒排/精确条件，配合 `INSERT INTO questions_fts`），确保任意 2+ 汉字查询均走 FTS5。<br>**迁移与体积预算**：<br>- 当前包体：`gaokao_math.db` = `56.84 MB`（`54.21 MiB`）+ 静态/JSON `~0.9 MB` = `~57.7 MB`（距 Vercel `250 MB` 未压缩上限余量 `~192 MB`）。<br>- 切换为 `trigram` 或 CJK bigram FTS5 后，FTS 影子表预计由当前 `~18.4 MB` 增至 **`~35–55 MB`**，全库体积增至 **`~75–95 MB`**，仍远低于 `250 MB` 红线；若未来题库扩容至 `40,000+` 题（预计 DB `~140–180 MB`），需在 `.db` 达 `150 MB` 阈值前实施“FTS 仅索引 `body + paper_name`（剥离长篇 `solution`）或对象存储外部托管”。 | 严格满足 `test_sqlite_indexes_and_fts5_exist`（`questions_fts` 存在且 `MATCH '导数'` 命中 `> 0` 行）及 `PRAGMA journal_mode = DELETE`、`?mode=ro&immutable=1`；同时保障 2 字与 3+ 字中文查询与当前 `LIKE` 100% 同等召回。 | 关键词检索延迟由 `22.393 ms`（单次）/ `171.071 ms`（5 词）降至 **`< 2 ms`**（**`> 10x` 提速**），同时 100% 保留中文子串召回率。 |
| **P1-2** | **HTTP `gzip` 响应压缩与 `/api/catalog` / `/api/stats` 预序列化缓存优化**（`server.py`） | 在 `server.py` `_JSON_CACHE` 中基于标准库 `zlib`/`gzip` 预计算并缓存 `(raw_bytes, gzip_bytes, etag)` 元组（按 `(mtime_ns, size)` 失效）；当客户端请求头含 `Accept-Encoding: gzip` 且响应体 `> 1024 B`（如 `/api/catalog` `252 KB`、`/api/stats` `85 KB`、`/api/paper`、`/api/compose`）时返回 `Content-Encoding: gzip`、`Vary: Accept-Encoding`（`HEAD` 仍返回 0 字节包体，`ETag` 区分或保留弱比较兼容）。 | 仅使用 Python 标准库 `zlib`/`gzip`；未带 `Accept-Encoding: gzip` 的客户端及既有单元测试收到完全一致的明文 JSON 与状态码。 | `/api/catalog`（`252 KB → ~42 KB`）与 `/api/stats`（`85 KB → ~18 KB`）公网传输载荷削减 **`78%–83%`**，显著降低 Serverless 出口流量与弱网首屏水合耗时。 |
| **P1-3** | **`CURATED_MOTHER_QUESTIONS` 共享 JSON 数据源统一**（消除 `SEAM-01` 与 `DUP-02`） | 将 `public/app.js` 内的 6 道精编母题数组抽离为权威单一数据源 `public/data/curated_mothers.json`（或 `question_bank/curated_mothers.json`），由 `audit_katex.mjs`、`test_frontend_rendering.py`、`verify_audit_remediations.py` 直接 `JSON.parse` / `json.load` 读取校验，彻底删除跨语言重复的 `extractArrayLiteral` / `_extract_js_array_literal` 源码文本切片逻辑。前端在打包期注入或于 `adaptor` 页签首次激活时异步加载缓存。 | 需原子级同步更新 `audit_katex.mjs`、`test_frontend_rendering.py`、`verify_audit_remediations.py` 与 `.vercelignore`（确保 `public/data/` 随前端静态包发布），保持 6 道母题与 24 个变式内容零变更。 | 彻底消除 `[DUP-02]` 与脆弱的 JS AST/正则源码提取接缝；`public/app.js` 再减重约 `~35 KB`。 |

---

### 3.3 P2（长期 / Long-Term）：增量 ETL 缓存、前端渐进式渲染与 CI 性能门禁

| 优先级 | 目标模块与问题 | 具体改造方案 | R4 契约保持策略 | 预期量化收益与验收门槛 |
| :--- | :--- | :--- | :--- | :--- |
| **P2-1** | **Stage-1 TeX 增量解析缓存（按文件 SHA-256）**（`scripts/pipeline/`） | 在 `scripts/pipeline/latex_cleaner.py` 引入内容寻址增量缓存（存于 `.gitignore` 忽略的 `.cache/stage1_tex_cache.json` 或 SQLite），缓存键由 `(rel_path, sha256(tex_bytes), sha256(latex_cleaner.py), sha256(gaokao_core/serializer.py), img_case_map_digest)` 构成。日常仅微调个别 `.tex` 错别字或样式时直接命中缓存的 Stage 1 试题列表，跳过未变更试卷的正则与括号平衡解析；提供 `--no-cache` 强制全量重解析选项。 | Stage 2 覆写、Stage 3 SQLite 排序插入与最终产出的 `gaokao_math.db` / `catalog.json` / `gaokao_analysis_data.json` 必须与全量构建字节级一致（由双次构建对比测试校验）。 | 单文件或少量 `.tex` 修复场景下，全库 ETL Stage 1 解析耗时预期降低 **`85%–95%`**，大幅缩短内容校对迭代反馈周期。 |
| **P2-2** | **长列表虚拟化与基于 `IntersectionObserver` 的增量 KaTeX 渲染**（`public/app.js`） | 针对整卷阅读弹窗（`#full-paper-modal`，单卷最多 24+ 题）、智能组卷预览区（`#composed-questions-list`）及 20–100 题检索分页列表：先插入纯占位或已执行 `formatMathHtml()` 的轻量卡片骨架，利用 `IntersectionObserver`（`rootMargin: '400px'`）仅对进入视口及预加载缓冲区的试题节点触发 `window.renderMathInElement()`；打印前（`beforeprint` / `printPaper()`）自动补齐全部未渲染节点确保导出完整。 | 保留 `formatMathHtml()` 同步纯函数语义与 KaTeX `throwOnError: false` 降级机制；不引入 React/Vue/第三方虚拟滚动库，纯原生 Web API 实现。 | 整卷打开与大分页渲染的主线程长任务（Long Task）峰值预期下降 **`60%–75%`**，消除切换整卷或快速滚动时的输入掉帧。 |
| **P2-3** | **CI 自动化性能回归阈值门禁**（`.github/workflows/ci.yml` + `scripts/benchmark_suite.py`） | 在 GitHub Actions CI 中新增非阻断/阈值化性能回归检查步骤：运行 `python3 scripts/benchmark_suite.py --bench-only --format json --out /tmp/ci_bench.json`，校验关键不变量（如 `image_case_map_populated_at_import == false`、`cold_start`、单题/组卷 `peak_tracemalloc_kb` 不越过基线上限、`Node formatMathHtml` 吞吐不退化超过安全容差），并将 JSON 报告保存为 CI Artifact 供长期趋势追踪。 | 只读执行，不修改仓库任何受控文件；使用相对倍率/内存上限阈值而非脆弱的绝对毫秒硬编码，避免共享 CI Runner CPU 抖动误报。 | 防止未来改动意外重新引入顶层磁盘遍历、23 列全表拉取或热路径正则退化，守住 M3 已取得的 `1.8x–5.4x` 性能红利。 |
