# GaokaoMath 核心业务流与技术债务治理文档 (`TECH_DEBT_AND_BUSINESS_FLOW.md`)

**仓库路径**：`/Users/paulrock/Antigravity/GaokaoMath`  
**适用版本**：Milestone 2（技术债务清理与测试覆盖完善后工作区状态）  
**运行基线**：Python `3.12`（零第三方运行时依赖，纯标准库）、SQLite 3（`PRAGMA journal_mode = DELETE`，`?mode=ro&immutable=1`）、Vanilla HTML/CSS/JS（`public/`）、Node.js `>=22.5.0`（开发/CI `katex@0.16.11` 与 `vm` 沙箱测试）  
**约束基准**：严格遵守 `SPEC.md` §2 定义的 **R4 兼容性与技术栈契约**（HTTP `/api/*` 协议、`gaokao_math.db` Schema 与只读模式、`vercel.json` / `api/index.py` / `.vercelignore` 部署契约、零外部 Python 运行时依赖、零多余 Node 运行时依赖）。

---

## 1. 核心业务流全景（End-to-End Architecture & Data Flows）

系统采用**“离线确定性三阶段 ETL 构库 + 纯标准库只读共享核心（`gaokao_core/`）+ 双模 HTTP/Serverless 服务 + 单页 Vanilla 前端 + 同源 CLI”**架构，所有运行时读路径均严格以只读不可变模式访问 SQLite，确保多端（Web、Vercel Serverless、CLI、统计白皮书）数据零漂移。

### 1.1 业务流一：三阶段确定性 ETL 与统计白皮书生成流水线

**核心入口**：`scripts/build_pipeline.py`（兼容封装：`scripts/build_question_bank.py`、`scripts/update_analysis_data.py`）与 `scripts/generate_analysis_report.py`。

```text
latex_source/content/**/*.tex + img/ + img_repaint/
   │
   ▼  [Stage 1: LaTeX 解析与清洗]  stage1_parse_corpus()
   │   - parse_single_tex(), strip_tex_comments(), clean_latex()
   │   - split_math_segments() & _expand_private_latex_macros() (复用 gaokao_core.serializer)
   │   - extract_choices(), extract_stem_images(), build_image_case_map()
   │   - infer_question_type(), infer_section_tag() (复用 gaokao_core.serializer)
   │   - analyze_problem_category(), compute_paper_scores(), evaluate_section_relative_difficulty()
   │   - generate_adaptation_guide()
   ▼
内存规范化 papers (775) + questions (16,273)
   │
   ▼  [Stage 2: 声明式四层覆写与不变量校验]  stage2_apply_overlays()
   │   1. data_overrides/base/papers.json               (29 套试卷元数据纠正，同步到所属试题)
   │   2. data_overrides/base/questions.json            (31 道试题定点修补与前后缀补全)
   │   3. question_bank/audit_labels/judge_*.json       (人工审校分类迁移并重算子标签)
   │   4. data_overrides/enrichment/*.json              (taxonomy_fixes, solutions_backfill, question_fixes)
   │      --skip-enrichment 可跳过第 4 层
   │   5. Post-Overlay Strict Invariants:
   │      - 全字段再执行 normalize_math_and_images() / clean_answer_hygiene() / _dedup_trailing_answer_line()
   │      - 对照磁盘大小写精确重算 images_json / has_image / has_solution_image
   │      - 依据 enrichment_manifest.json 强制校验 primary_category -> allowed_subtags
   ▼
零漂移规范化实体集合
   │
   ▼  [Stage 3: 原子化写库与分析 JSON 生成]
   ├──► stage3_write_sqlite() ──► tempfile + os.replace ──► question_bank/gaokao_math.db
   │      (PRAGMA journal_mode=DELETE, FK=ON, 5 indexes, questions_fts unicode61, VACUUM)
   └──► generate_analytics_and_catalog_from_db() (?mode=ro 读取 DB + analysis_editorial.json)
          ├──► _atomic_write_text() ──► question_bank/catalog.json
          └──► _atomic_write_text() ──► analysis/gaokao_analysis_data.json
   │
   ▼  [白皮书生成与零漂移校验]  scripts/generate_analysis_report.py
      - open_readonly_db(?mode=ro) 聚合全库指标与磁盘资产计数
      - check_analysis_json_drift() (--strict-json-check 时若有偏差返回退出码 2)
      - _atomic_write_text() ──► analysis/GAOKAO_MATH_COMPREHENSIVE_ANALYSIS.md
```

**关键设计细节**：
1. **解析与宏展开同源**：Stage 1 导入 `gaokao_core.serializer` 的 `_PRIVATE_LATEX_MACROS`（`\R, \C, \N, \Z, \e, \i, \bs`）、`_expand_private_latex_macros`、`_is_escaped_at`、`_tokenize_math_segments`、`infer_question_type`、`infer_section_tag`，以及 `gaokao_core.repository` 的 `CANONICAL_CATEGORY_ORDER` 与 `CANONICAL_QUESTION_TYPES`。
2. **确定性构建与沙箱隔离**：所有路径扫描、字典覆写遍历、SQL `INSERT` 排序（`(year, paper_id)` 与 `(year, paper_id, question_number)`）及子标签排行均按确定性键排序，并固定 `BUILD_DATE_DETERMINISTIC`；通过 `--out-dir <tmp>` 可在临时目录无副作用重演全流程；`--analytics-only`（及 `update_analysis_data.py`）支持直接基于既有只读 DB 再生 `catalog.json` 与 `gaokao_analysis_data.json`。
3. **新高考核心支柱均分口径**：`generate_analytics_and_catalog_from_db()` 与 `generate_analysis_report.py` 均严格限定 `track = '新高考'` 且 `year >= 2020` 计算 `core_pillars.avg_score`，同时保留 `all_2020_2026_avg_score` 与 `historical_avg` 作为透明对照。

---

### 1.2 业务流二：HTTP API 与双模服务架构（本地开发 vs Vercel Serverless）

**核心入口**：`server.py`（`GaokaoAPIHandler` 与 `GaokaoMathHandler`）、`api/index.py`（`handler(GaokaoAPIHandler)`）、`vercel.json`、`.vercelignore`、`gaokao_core/{db,repository,composer,serializer}.py`。

```text
客户端请求 (Browser / CLI / API Client)
   │
   ├──[Vercel Serverless 模式]──────────────────────────────────────────────────┐
   │   vercel.json (version: 2)                                                  │
   │   - /img/(.*), /img_repaint/(.*) ──► jsDelivr CDN (直达外部图床)             │
   │   - /api/* ──► rewrite ──► /api/index.py?__route__=<route> (maxDuration=10) │
   │   - api/index.py:handler 继承 GaokaoAPIHandler（零静态文件/图片本地暴露）       │
   │                                                                             │
   └──[本地多线程服务器模式]─────────────────────────────────────────────────────┤
       server.py:GaokaoThreadingServer + GaokaoMathHandler(_allow_root_route_param=False)
       - 静态资源严格限定 public/；图片路由 /img/*, /img_repaint/*                 │
       - 本地缺失图片返回 307 Location -> build_safe_cdn_redirect_url()           │
                                                                                 ▼
                 GaokaoAPIHandler._resolve_request()
                 - 仅解析 self.path（忽略 X-Matched-Path / X-Forwarded-Uri 防伪造）
                 - ?__route__= / ?route= 校验 ALLOWED_API_ROUTES 并无损合并 query 参数
                 - 规范化 /api/* 尾部斜杠
                           │
            ┌──────────────┴──────────────┐
            ▼                             ▼
   [OPTIONS / GET / HEAD]         [POST /api/compose]
   - _API_ROUTE_SPECS 统一驱动      - _read_json_body(): 唯一 Content-Length (1..65536),
   - HEAD 严格发送 0 body bytes       短读检测, 非法返回 400 / >64KB 返回 413
   - CORS 仅对 is_api=True 生效    - compose_paper(conn, payload) (5 预设模板)
   - 全响应含 X-Content-Type-Options: nosniff
            │
            ▼
   _run_api_endpoint() 统一异常映射 (400 / 404 / 413 / 503 / 500 JSON)
            │
            ├──► 静态缓存 JSON: _load_cached_analysis_json() / _load_cached_catalog_json()
            │    - 线程安全 _JSON_CACHE（按文件 mtime_ns + size 键值失效）
            │    - RFC 9110 ETag + Cache-Control: public, max-age=300 + If-None-Match -> 304
            │
            └──► 只读 SQLite 查询引擎: gaokao_core
                 - db.py: get_db() (?mode=ro&immutable=1), get_schema_info() (PRAGMA database_list)
                 - repository.py: list_papers, get_paper_detail, search_questions, get_question_by_uid,
                   get_similar_question (6 层降级 + ORDER BY uid ASC + OBSOLETE_QUESTION_FILTER_SQL)
                 - composer.py: _PoolSampler (UID + normalize_body_fingerprint 去重)
                 - serializer.py: serialize_question, serialize_paper (严格剔除 file_path)
```

**核心端点与契约矩阵**：

| 路由（含别名） | 方法 | 核心逻辑与共享函数 | 缓存 / 安全边界 |
| :--- | :--- | :--- | :--- |
| `/api/health` | `GET`/`HEAD`/`OPTIONS` | `get_health(conn)` 返回库内试卷/试题数 | DB 缺失返回 `503` |
| `/api/stats`, `/api/analysis` | `GET`/`HEAD`/`OPTIONS` | `_load_cached_analysis_json()` | `ETag` + `If-None-Match` `304` |
| `/api/catalog` | `GET`/`HEAD`/`OPTIONS` | `_load_cached_catalog_json()` + `get_catalog_metadata_from_db()` | `ETag` + `If-None-Match` `304` |
| `/api/papers` | `GET`/`HEAD`/`OPTIONS` | `list_papers()`（可选分页；`limit` 限 `1..100`） | 剔除 `file_path`；`64-bit` 整数校验 |
| `/api/paper`, `/api/paper_detail` | `GET`/`HEAD`/`OPTIONS` | `get_paper_detail()` + `summarize_serialized_questions()` | 缺失 `paper_id` `400`，未命中 `404` |
| `/api/questions` | `GET`/`HEAD`/`OPTIONS` | `search_questions()`（转义 `LIKE` 子串 / 预留 `trigram` FTS5） | `limit` 限 `1..100`；`uid` 精确直查 |
| `/api/question` | `GET`/`HEAD`/`OPTIONS` | `get_question_by_uid()` | 缺失 `uid` `400`，未命中 `404` |
| `/api/question/similar`, `/api/similar` | `GET`/`HEAD`/`OPTIONS` | `get_similar_question()`（`seed` 可复现、旧大纲过滤、`exclude` 去重） | 6 级退化检索均空时返回 `404` |
| `/api/compose` | `POST`/`OPTIONS` | `compose_paper()`（`new_gaokao_standard`, `high_order_focus`, `full_paper`, `timed_objective`, `topic_drill`） | `Content-Length` `1..65536`（`413`） |

---

### 1.3 业务流三：单页前端交互流（`public/index.html` + `public/app.js` + `public/style.css`）

前端为**单一权威目录 `public/`**，不依赖任何构建工具或第三方运行时打包器，支持 Browser 与 Node `vm` 双模式加载（`module.exports` 导出纯净化器、`window.GaokaoMathApp` 暴露调试入口）。

1. **启动水合与 Hash 深度路由**：
   - `DOMContentLoaded` 依次执行：主题图标同步、`setupGlobalDelegation()`（全局单一 `[data-action]` 事件委托，零内联 `on*=` 处理器）、`setupInputListeners()`（防抖检索与输入绑定）、`populateFallbackDropdowns()`、本地存储恢复（`gaokao_basket`、`gaokao_wrongbook` 经 `normalizeStoredList`/`normalizeStoredWrongbook` + `compressQuestionForStorage` 规范化）。
   - `initCatalogAndStats()` 通过 `Promise.allSettled` 并行拉取 `/api/catalog` 与 `/api/stats`，回填下拉框、顶部徽章及分析看板数据；随后 `handleHashRoute(true)` 使用 `safeDecodeURIComponent()` 安全解析 `#paper=`、`#question=`、`#tab=`，避免畸形 `%` 编码中断首屏渲染。
2. **六大功能页签与并发竞争防护**：
   - **真题套卷（`papers`）与全卷阅读模态窗（`#full-paper-modal`）**：支持年份/省份/科类/关键字/年代快捷过滤；通过 `requestSeq.papers`、`requestSeq.paperDetail` 与 `AbortController` 消除快速切换竞态；阅读器支持**教师解析版 / 学生模考版**切换、单题/全卷入篮、分享链接与防重复入篮锁（`state.addingPapers`）。
   - **单题检索（`explorer`）**：支持 1952–2026 年区间、32 省市、6 科类、10 大一级知识域、题型/分节、难度、配图与 4 种排序；防抖搜索与 `AbortController` + `requestSeq.questions` 保证乱序响应自动丢弃；支持快速直达整卷（`handleQuickJump`）。
   - **智能组卷（`composer`）**：对接 `POST /api/compose` 五大预设与自定义试卷篮/错题本成卷；支持 HTML5 拖拽与上下按钮重排（`reorderComposedQuestion`）、基于 `computeContiguousSections()` 的相邻分段题头重算、**就地分值编辑**（`updateComposedQuestionScore` 原位更新 DOM 节点而不销毁焦点与 KaTeX DOM）、基于 `swappingUids` + `composerSlotMap` `WeakMap` + `composeGeneration` 的并发安全“换一题”（`/api/question/similar`）。
   - **教师 / 学生模考与 120 分钟倒计时引擎**：`reader` 与 `composer` 共用统一状态机 `state.quiz[context]`；`parseObjectiveAnswer()` 归一化单/多选标准答案，`handleQuizOptionClick()` 原位切换选中态，`gradeQuiz()` 计算单选全分、多选漏选按比例得分（`Math.max(1, Math.round(score * picked / correct))`）及错题汇总，`addQuizWrongsToWrongbook()` 一键收录错题。
   - **精编变式工坊（`adaptor`）**：内置 6 道人工审校高频新高考母题（`CURATED_MOTHER_QUESTIONS`，各含 4 维成品变式）与任意 DB 试题动态模板生成（`buildDynamicMotherAndVariants` 基于 `adaptation_json` 的 `adaptable_parameters`、`variation_strategies`、`core_invariants`）；支持实时在线微调编辑、KaTeX 预览与独立对比讲义打印（`printMotherVariantComparison`）。
   - **个人错题本（`wrongbook`）与 75 年数据大屏（`analytics`）**：错题本支持错因标签、按 UID 防抖的个人笔记（`wrongbookNoteTimers`）、`5 MB` 上限校验的 JSON 备份导出/导入（`exportWrongbookJson` / `handleWrongbookImportFile`）及一键生成“错题巩固卷”；数据大屏基于 Chart.js 4.4.0 渲染知识域/难度演进折线图、32 省市交互热力矩阵（点击直达对应省份真题）、新高考核心支柱均分对比图与 6 省命题风格雷达图（CDN 不可用时展示优雅降级提示与表格视图）。
3. **多格式专业导出与安全渲染管道**：
   - **导出引擎**：共享 `buildPaperLatexDocument()`（`ctexart` + XeLaTeX 宏序言 + 表格/图片转换）与 `buildPaperMarkdownDocument()`（学生版隐藏答案/教师版保留带 `>` 前缀的多行引用块），以及单一 `public/style.css` `@media print` 驱动的浏览器 PDF 打印（`.printing-modal`、`.student-item` / `.teacher-item`）。
   - **数学优先转义与 XSS 净化管线（`formatMathHtml`）**：
     1. 线性扫描 `tokenizeMathSegments()` 识别 `$$...$$`、`\[...\]`、`\(...\)`、`$...$`（尊重反斜杠奇偶转义与块级标签剥离）；
     2. 规范化题干外 `（\quad）` 为全角括号空白而不误伤公式内 `\quad`；
     3. 对每处数学片段进行 `&`/`<`/`>` 实体转义（彻底解决 `<b`/`<p`/`<i` 不等式被 HTML5 解析器吞噬的问题），并用每次调用独立生成的 PUA 哨兵 `createMathSentinel(input)` 占位；
     4. 非数学部分经 `sanitizeHtmlFragment()`（浏览器走 `sanitizeHtmlViaDom()`，Node 走 quote-aware 线性扫描器 `sanitizeHtmlPure()`）严格执行标签/属性/`img src` 白名单净化、关键词 `<mark class="search-hl">` 高亮（在实体转义前切分，避免破坏 `&lt;` 等实体），最后仅在纯文本节点中还原数学片段交由 `katex@0.16.11` 渲染。

---

### 1.4 业务流四：CLI 核心工作流（`scripts/gaokao_cli.py`）

CLI 与 HTTP 服务 100% 共享 `gaokao_core` 只读引擎（`_open_cli_db()` 统一封装 `closing(get_db())`），通过 `_positive_int` 参数校验、`_silence_broken_pipe()` 管道安全退出（`BrokenPipeError` 静默返回 `0`）以及 `_write_output_safely()` 原子写文件（`tempfile.mkstemp` + `os.replace`，拒绝目录目标）提供 6 个子命令：

| 子命令 | 核心依赖（`gaokao_core`） | 主要参数与边界 | 输出模式 |
| :--- | :--- | :--- | :--- |
| `papers` | `list_papers()` | `--year`, `--province`, `--track`, `--keyword`, `--limit (1..1000)`, `--offset` | `text` / `json` |
| `paper` | `find_paper_id()` + `get_paper_detail()` + `render_paper_markdown()` | 位置参数 `paper_id` 或 `--year`/`--province`/`--paper-name`, `--with-answers`, `--output` | `text` / `md` / `json` |
| `search` | `search_questions()` + `parse_bool_filter()` | `--year`, `--year-min/max`（校验 `min <= max`）, `--province`, `--track`, `--category`, `--difficulty`, `--section`, `--keyword`, `--has-image`, `--sort`, `--limit (1..100)`, `--offset` | `text` / `json` |
| `info` | `get_question_by_uid()` + `clean_text_for_markdown()` | 位置参数 `uid` | `text` / `json`（缺题返回退出码 `1`，JSON 模式输出 `{"error": ...}` 至 `stderr`） |
| `compose` | `compose_paper()` + `render_paper_markdown()` | `--preset`（5 种）, `--seed`, `--year`, `--paper-id`, `--paper-name`, `--category`, `--difficulty`, `--count (4..15)`, `--paper-title`, `--allow-old-syllabus`, `--with-answers`, `--output` | `md` / `json` |
| `stats` | `get_db_stats()` | 无过滤参数 | `text`（含 ASCII 条形图）/ `json` |

---

## 2. 技术债务台账与 M2 清理登记表（Technical Debt Inventory & Cleanup Registry）

下表汇总自 M1 审计报告（`docs/SWARM_AUDIT_REPORT.md`）及 `SPEC.md` §3.2 所识别的全部技术债务项，并经逐文件核验当前工作区代码后，明确标注 **M2 已清理（Cleaned in M2）** 与 **延后至 M3（Deferred to M3）** 的处置状态、精确变更位置及 R4 约束说明。

### 2.1 后端核心与 HTTP 服务（`gaokao_core/`、`server.py`、`api/index.py`）

| 编号 | 模块 / 位置 | 债务类型 | 问题描述 | M2 处置状态 | 精确变更 / M3 演进与 R4 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `TD-BE-01` | `gaokao_core/serializer.py:56-61, 167-200`<br>`gaokao_core/repository.py:16-24, 91, 726-728`<br>`gaokao_core/composer.py:22-32, 86-87` | 跨模块逻辑重复 | 旧大纲过滤标记/SQL、完备题目校验（`is_complete_question`）、分值与难度聚合（`summarize_serialized_questions`）在 `repository.py` 与 `composer.py` 重复实现 | **Cleaned in M2** | 统一收口至 `gaokao_core/serializer.py`（`OBSOLETE_SECTION_MARKERS`、`OBSOLETE_BODY_MARKERS`、`OBSOLETE_QUESTION_FILTER_SQL`、`is_obsolete_question`、`is_complete_question`、`summarize_serialized_questions`），`repository.py` 与 `composer.py` 直接复用。 |
| `TD-BE-02` | `gaokao_core/repository.py:86-168`<br>`gaokao_core/composer.py:19-20, 77-83`<br>`server.py:48-49, 321-333` | 参数校验逻辑重复 | 64 位整数校验、可选整数解析及布尔参数解析在 `repository.py`、`composer.py`、`server.py` 各自重复 | **Cleaned in M2** | 统一提取至 `gaokao_core/repository.py`（`validate_sqlite_int`、`parse_optional_int`、`parse_bool_value`、`parse_bool_filter`），`composer.py` 与 `server.py` 直接委托调用。 |
| `TD-BE-03` | `server.py:77-92, 464-544` | 路由表双份维护 | `ALLOWED_API_ROUTES` 与 `_dispatch_api_get` / `do_POST` / `do_OPTIONS` 分散在多处 `if/elif` 分支，存在新增端点漂移风险 | **Cleaned in M2** | 合并为单一权威路由注册表 `_API_ROUTE_SPECS`（映射 `route_key -> (allowed_methods, handler_method_name, accepts_query_dict)`），由其派生 `ALLOWED_API_ROUTES = frozenset(_API_ROUTE_SPECS.keys())` 并统一驱动 `do_OPTIONS`、`_dispatch_api_get`、`do_POST` 与 `_run_api_endpoint()`。 |
| `TD-BE-04` | `gaokao_core/repository.py:589-592, 616-618` | 边缘语义文档化 | `search_questions(..., uid=...)` 会覆盖其他过滤条件，且 `year_min > year_max` 返回 `200 {total:0}` 而非 `400`（`M1-BE-07`、`M1-BE-08`） | **Cleaned in M2** | 在 `search_questions` 文档字符串中明确定义向后兼容契约：传 `uid` 时执行单题精确快捷查找；`year_min > year_max` 安全返回空集以避免前端区间联动切换误报 `400`。 |
| `TD-BE-05` | `gaokao_core/composer.py:408-409` | 空池边界不一致 | `_compose_high_order_focus()` 在 `压轴` 池为空时返回 `200`（`total_questions: 0`），与 `_compose_topic_drill()` 抛 `NotFoundError` 不一致（`M1-BE-12`） | **Cleaned in M2** | 在 `composer.py:408-409` 增加 `if not rows: raise NotFoundError("No matching questions found for high-order focus")`，并在 `test_gaokao_core.py:772` 增加单元测试。 |
| `TD-BE-06` | `server.py:97-112` | Serverless 冷启动耦合 | `IMAGE_CASE_MAP` 与 `IMAGE_REPAINT_CASE_MAP` 在模块导入阶段即全量遍历 `IMG_DIR` / `IMG_REPAINT_DIR`（`4,347` 文件），连带 `api/index.py`（从不提供本地图片）也会执行（`M1-SRV-06`） | **Deferred to M3** | 零功能缺陷且无符号链接越权；M3 将其延迟为 `GaokaoMathHandler` 线程安全懒加载（保留 `server.IMAGE_CASE_MAP` 兼容访问接口或按需初始化），降低 Vercel Serverless 冷启动耗时（需在 M3 基准测试中定量对比）。 |
| `TD-BE-07` | `gaokao_core/repository.py:219-256`<br>`question_bank/gaokao_math.db` | FTS5 分词器与全库检索效率 | 生产 DB `questions_fts` 采用 `tokenize='unicode61'`，而 `build_keyword_filter()` 仅在 `trigram` 时启用 FTS5（运行时走转义 `LIKE` 扫描以保证 100% CJK 子串召回，见 `M1-BE-06`） | **Deferred to M3** | M2 已在 `repository.py:223-231` 补全契约注释说明原因并同步更新三语 README。因 **R4** 要求 `questions_fts` 存在且 `MATCH '导数'` 命中（`test_data_integrity.py` / `test_security_and_api.py`），M3 需开展 `LIKE` vs `trigram` FTS5 性能、召回率与 DB 体积基准评估后再决策是否切换索引或保留现状。 |
| `TD-BE-08` | `gaokao_core/repository.py:784-789`<br>`gaokao_core/composer.py:189-211, 366-390, 492-505` | 大宽表投影与内存过滤 | `get_similar_question()` 每层查询 `SELECT <23 列>` 全量行后在 Python 过滤指纹；`compose_paper()` 批量拉取全列候选池后再过滤筛选 | **Deferred to M3** | M3 可优化为先查询轻量列（`uid, body, section, answer, solution, year, primary_category, difficulty`）并在最终选定 `uid` 后回查完整 23 列（严格保持 `ORDER BY uid ASC` 与 `seed` 确定性，R4 输出格式零变化）。 |

---

### 2.2 前端单页应用（`public/app.js`、`public/index.html`、`public/style.css`）

| 编号 | 模块 / 位置 | 债务类型 | 问题描述 | M2 处置状态 | 精确变更 / M3 演进与 R4 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `TD-FE-01` | `public/app.js:13-43, 862, 889, 994, 1140, 1149, 1161` | 静默异常吞没 | 多处 `localStorage` 读写、URL Hash 更新、URI 解码与错误响应解析存在静默 `catch (e) {}` | **Cleaned in M2** | 引入统一诊断日志 `logDevDebug(context, err)` 与容错封装 `safeStorageGet()` / `safeStorageSet()`（含配额超限 Toast 提示），消除全文件静默空 `catch` 块。 |
| `TD-FE-02` | `public/app.js:1025-1070, 2663-2702` | 重复 UI 渲染逻辑 | Reader 与 Composer 存在重复的配图渲染、答案回退提示、解析展示、主观题留白栏与答案解析框模板 | **Cleaned in M2** | 统一抽离 `renderExtraImagesHtml()`、`renderAnswerTextHtml()`、`renderSolutionContent()`、`renderStudentAnswerBlankHtml()`、`renderPaperAnswerSolutionBoxHtml()` 共用渲染函数。 |
| `TD-FE-03` | `public/app.js:3572-3678, 3680-3715, 5626-5654` | 导出文档构建重复 | `exportPaperLatex`/`exportReaderPaperLatex` 与 `exportPaperMarkdown`/`exportReaderPaperMarkdown` 重复拼接 XeLaTeX 序言与 Markdown 结构 | **Cleaned in M2** | 抽取统一构建器 `buildLatexPreamble()`、`buildPaperLatexDocument()`、`buildPaperMarkdownDocument()`，并暴露至 `window.GaokaoMathApp` 便于单测与调试。 |
| `TD-FE-04` | `public/app.js:742-752, 2282-2375` | 组卷与测验状态初始化重复 | `quiz.reader`/`quiz.composer` 初始化与多处加载组卷对象（`paper_title`/`total_score`/`difficulty_distribution`/`composeGeneration`）存在重复拼装 | **Cleaned in M2** | 抽取 `createEmptyQuizState()`、`buildAndLoadComposedPaper()`、`recomputeComposedPaperMeta()`、`updateComposerStatsUI()`、`formatComposerSectionHeading()`。 |
| `TD-FE-05` | `public/app.js`（`5,666` 行） | 超大单文件“上帝模块” | 15 个功能分区耦合在同一 IIFE 与全局可变 `state` 中，阅读与局部维护成本高 | **Deferred to M3** | M3 在保持 `<script defer src="/app.js">` 单文件运行时兼容性（或零构建工具可加载模块化组织）、`window.GaokaoMathApp`、`module.exports` 及 `const CURATED_MOTHER_QUESTIONS = [...]` 审计提取锚点前提下，推进内部命名空间解耦与 `formatMathHtml()` 单遍正则/缓存优化。 |
| `TD-FE-06` | `public/app.js:650-663`<br>vs `gaokao_core/repository.py:48-68` | 前后端静态常量镜像 | `DEFAULT_PROVINCES`、`DEFAULT_TRACKS`、`DEFAULT_CATEGORIES` 作为后端不可达时的降级兜底常量保留在 `public/app.js` | **Deferred to M3** | 运行时正常情况均由 `/api/catalog` 动态水合覆盖；M3 可评估由构建流水线同步生成前端兜底清单或维持精简离线兜底。 |

---

### 2.3 ETL 流水线、CLI、报告生成器与 KaTeX 审计（`scripts/*`）

| 编号 | 模块 / 位置 | 债务类型 | 问题描述 | M2 处置状态 | 精确变更 / M3 演进与 R4 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `TD-PL-01` | `scripts/build_pipeline.py:46-57, 2510` | 跨层重复与 `新高考` 过滤口径 | 私有 LaTeX 宏字典/展开、反斜杠转义、数学分段分词器、`infer_question_type`/`infer_section_tag`、规范分类/题型清单在 `build_pipeline.py` 与 `gaokao_core` 重复；`new_gaokao_ids` 缺少 `year >= 2020` 显式约束（`M1-PL-10`） | **Cleaned in M2** | `build_pipeline.py` 直接从 `gaokao_core.repository` 与 `gaokao_core.serializer` 导入上述常量与函数；`new_gaokao_ids` 已显式补充 `and r[1] >= 2020`（`line 2510`）。 |
| `TD-PL-02` | `scripts/generate_analysis_report.py:989-1035` | 非原子写入与未捕获异常 | `--out` 直接调用 `.write_text()` 存在半写风险，缺失 DB 或 JSON 损坏时输出原始 traceback（`M1-PL-14`） | **Cleaned in M2** | 新增 `_atomic_write_text()`（`mkstemp` + `os.replace`）并在 `main()` 捕获 `(FileNotFoundError, OSError, json.JSONDecodeError, sqlite3.Error, ValueError, KeyError)` 统一返回退出码 `1`。 |
| `TD-PL-03` | `scripts/build_pipeline.py`（`2,678` 行） | 超大单文件流水线 | Stage 1 TeX 解析、分类规则、Stage 2 覆写引擎与 Stage 3 SQLite/JSON 构建全部集中于单文件 | **Deferred to M3** | M3 可拆分为 `scripts/pipeline/`（如 `parser.py`、`taxonomy.py`、`overlays.py`、`sqlite_builder.py`），严格保持 `scripts/build_pipeline.py`、`scripts/build_question_bank.py`、`scripts/update_analysis_data.py` CLI 入口 100% 不变。 |
| `TD-PL-04` | `scripts/build_pipeline.py:2311-2515`<br>`gaokao_core/repository.py:325-350` | 分析与目录构建冗余 SQL | `generate_analytics_and_catalog_from_db()` 与 `get_catalog_metadata_from_db()` 对 `questions` / `papers` 多次重复全表扫描聚合 | **Deferred to M3** | M3 可在保持输出 JSON 字节级一致的前提下合并单趟 SQL 聚合查询，提升 `--analytics-only` 与 `/api/catalog` 冷加载速度。 |
| `TD-PL-05` | `scripts/audit_katex.mjs:76-122`<br>vs `tests/test_frontend_rendering.py:30-58` | JS 源码提取辅助逻辑重复 | `extractArrayLiteral`（提取 `CURATED_MOTHER_QUESTIONS`）在两处分别维护 | **Deferred to M3** | M3 可评估抽离为轻量共享测试/审计辅助 `.mjs` 模块（不引入任何 npm 新依赖）。 |

---

### 2.4 验证器、测试基础设施、配置与文档（`tests/*`、`vercel.json`、`.vercelignore`、`README*.md`、`.github/workflows/ci.yml`）

| 编号 | 模块 / 位置 | 债务类型 | 问题描述 | M2 处置状态 | 精确变更 / M3 演进与 R4 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `TD-TST-01` | `tests/systematic_verifier.py:8, 288, 593-637, 688, 814, 877, 896-901, 933-956, 1007-1008, 1237, 1259-1270, 1312, 1346` | 宽泛 `except Exception` 与校验盲区 | 存在 3+ 处静默吞异常、Phase 0 漏检 `catalog.json` 的 `years`/`tracks`/`sections`/`question_types`、Phase 3 允许 4 选项单选出现 `E`/`F`、Phase 4 跳过 2000 年前分值守恒、Phase 5 仅扫描单换行定界符、Phase 8 对缺失 UID 静默哈希空串、`L0~L8` 与 `[L1-L8]` 文案不一致（`M1-TST-05`） | **Cleaned in M2** | 全面替换宽泛 `except Exception` 为精确 JSON/OS/UTF-8 异常并累计 `self.diagnostics`；补全 `catalog.json` 全字段互锁；Phase 3 增加 `ord(ans) - ord('A') < len(opts)` 越界拦截；Phase 4 覆盖全量正分值试卷（含互斥选考逻辑）；Phase 5 使用 `extract_math_segments` 全 4 种定界符；Phase 8 显式报错缺失的 `signoff_state.json` UID；统一 `L0 ~ L8` 标题。 |
| `TD-TST-02` | `tests/verify_audit_remediations.py:36-143` | 脆弱字符串切片 | 此前依赖 UID 字符串定位切片提取 `CURATED_MOTHER_QUESTIONS` 片段（`M1-TST-06`） | **Cleaned in M2** | 引入引号/注释感知的 `_skip_js_string_or_comment()`、`_extract_js_array_literal()` 与 `_split_top_level_js_objects()` 结构化解析器，精确隔离母题与变式片段。 |
| `TD-CFG-01` | `.vercelignore:3-4` | 过期配置注释 | 注释仍写 `< 40MB uncompressed`，与当前 `56.8 MB` DB 实际体积不符（`M1-CFG-01`） | **Cleaned in M2** | 更新为准确数据：`~57.7 MB decimal / ~55.0 MiB uncompressed: 56.8 MB gaokao_math.db + ~0.9 MB static/JSON bundle, well below Vercel's 250 MB limit`。 |
| `TD-DOC-01` | `README.md`, `README_EN.md`, `README_JA.md` | 文档与运行时漂移 | 三语 README 此前宣称运行时检索走 FTS5，且标注 `Python 3.9+` 并遗漏部分 `/api/*` 参数与别名（`M1-DOC-01`, `M1-DOC-02`） | **Cleaned in M2** | 同步全部三语 README：明确运行时关键词检索采用转义 SQLite `LIKE`（并保留 `unicode61` `questions_fts` 与 `trigram` 分支）、统一 `Python 3.10+` 要求，并补全 `/api/paper_detail`、`/api/similar`、`paper_id`、`uid`、`seed`、`question_type`、`section_group` 等完整参数表。 |
| `TD-TST-03` | `tests/test_data_integrity.py:90, 104, 177`<br>vs `tests/systematic_verifier.py:186-272` | 辅助函数重复与 TeX 检查细节 | `extract_math_segments` / `open_db_ro` / `build_exact_disk_image_sets` 等辅助函数跨测试文件存在重复；`test_data_integrity.py` 仍有 1 处 JSON `except Exception` | **Deferred to M3** | 建议在 M3 抽离 `tests/helpers.py` 复用只读 DB 打开与磁盘图片集合遍历逻辑，并将 `test_data_integrity.py:90` 收窄为 `(json.JSONDecodeError, TypeError)`。 |
| `TD-CFG-02` | `.github/workflows/ci.yml:48-55` | CI 门禁扩展 | CI 已运行 Python `SyntaxWarning` 检查、`node --check`、`audit_katex.mjs --fail-on-warnings` 与全量 `unittest`，尚未纳入 `systematic_verifier.py` 与 `generate_analysis_report.py --strict-json-check`（`M1-CFG-02`） | **Deferred to M3** | M3 在评估 CI 总耗时预算后，决定是否将 `--skip-api` / 完整 `systematic_verifier.py` 与白皮书零漂移校验接入 GitHub Actions。 |
| `TD-OVR-01` | `data_overrides/base/analysis_editorial.json:138-228` | 编辑稿静态占位数值 | `core_pillars` 内的初始静态数值会被 Stage 3 动态 SQL 计算无条件覆盖并重排（`M1-OVR-01`） | **Deferred to M3** | 运行时无影响（`--strict-json-check` 已验证零漂移）；M3 可在编辑稿中将覆盖字段标记为模板占位或同步最新数值以消除阅读歧义。 |

---

## 3. M2 测试覆盖矩阵（Test Coverage Matrix）

在 Milestone 2 中，测试体系在严格保持**全只读（`?mode=ro`、`tempfile.TemporaryDirectory()`、不修改受控仓库文件）**与**零额外运行/开发依赖（纯 Python `unittest` + Node `vm`）**的前提下，全面补齐各层覆盖空白；全套 `unittest` 测试共计 **122 个测试方法**，并搭配 **50 项** L0–L8 系统级只读校验与全库 KaTeX 编译审计：

| 测试层次 / 套件 | 文件路径 | 核心覆盖范围与验证要点 | M2 定稿规模 / 状态 |
| :--- | :--- | :--- | :--- |
| **1. 后端核心引擎 (`gaokao_core/*`)** | `tests/test_gaokao_core.py` | - **`db.py`**：缺失 DB 抛 `FileNotFoundError`、严格只读拦截写入、`_SCHEMA_CACHE` 按 `(path, mtime_ns, size)` 缓存与失效、`:memory:` DB 隔离、`trigram`/`unicode61`/`default`/`none` 分词器探测、缺省可选列兼容查询。<br>- **`repository.py`**：`escape_like`、`parse_bool_filter`、`build_section_filter`（含 `选考`/`附加`/`其他`/`：`）、`build_question_type_filter` 降级分支、`build_keyword_filter`（`trigram` vs `LIKE`）、`find_paper_id` 确定性决胜、`get_similar_question` 6 层退化 + `seed` 可复现 + `NotFoundError`、`get_db_stats`/`get_health`、`list_papers` 分页 vs 全量、`get_question_by_uid` & `get_catalog_metadata_from_db`。<br>- **`serializer.py`**：`safe_json_loads`、`is_obsolete_question`/`is_complete_question`、`normalize_body_fingerprint`、`_expand_private_latex_macros` 与嵌套 `\myarc`、`clean_text_for_markdown`、`format_blockquote`、`summarize_serialized_questions` & `render_paper_markdown`。<br>- **`composer.py`**：非法入参抛 `BadRequestError`、全 5 种 preset 跨多 `seed` 确定性、`allow_old_syllabus` 题池隔离、`high_order_focus` 空池抛 `NotFoundError`。 | **27 个测试方法** |
| **2. HTTP `/api/*` 安全与 R4 契约** | `tests/test_security_and_api.py` | - **安全边界**：目录穿越（9 组向量）、伪造 `X-Matched-Path` 头忽略、目录探测防路径泄露、`limit=-1`/`offset=-1` 钳制、超 64 位整数 `400`、恶意 `Content-Length`（`abc`/缺失/重复/`0`/负数/`>65536` `413`）、`HEAD` 零字节响应体、jsDelivr `307` 开放重定向拦截、双重编码图片路径 `404`、CORS 严格限定 `is_api=True`、`BrokenPipeError` 断流安全。<br>- **M2 HTTP 契约扩充 (`TestM2HTTPContractExpansion`)**：全路由 `OPTIONS` 预检与未知路径 `405`、`/api/catalog` & `/api/stats` 强弱 `ETag`/`If-None-Match` `304`、`/api/paper_detail` & `/api/similar` 别名、`/api/question` `400`/`404`/`200`、`/api/question/similar` `exclude` 与 `seed` 确定性、`/api/compose` `404` 场景、`POST` 非组卷路由 `404`、尾部斜杠 `/api/health/`、本地静态 `304` + 缺失图片 `307` + 大小写不敏感 `IMAGE_CASE_MAP` 命中。<br>- **R4 部署与 SQLite 契约 (`TestR4DeploymentAndSQLiteContract`)**：`journal_mode=delete`、`integrity_check=ok`、`foreign_key_check` 0 违例、5 个二级索引与 `questions_fts` 完整、`api/index.py` 仅继承 `GaokaoAPIHandler`、`vercel.json` 重写与 `ALLOWED_API_ROUTES` 一致性、`.vercelignore` 排除项及 `requirements.txt` 零第三方包。 | **37 个测试方法** |
| **3. 前端渲染安全与纯 Node `vm` 交互** | `tests/test_frontend_rendering.py`<br>`tests/test_frontend_interactions.py` | - **`test_frontend_rendering.py`（7 方法）**：`web_system/` 退役确认、`node --check public/app.js`、XSS 注入拦截（`<script>`、`onerror`、`javascript:`、`<svg>`、`<iframe>`）、数学公式 `<p`/`<b`/`<B`/`<i`/`<x`/`<j` 不等式保护、关键词高亮不破坏 HTML 实体、PUA 哨兵防碰撞/防属性注入、`sanitizeHtmlPure` 属性内 `>`/`<!--` 处理、`（$\quad$）` 定界符保护、`handleHashRoute` 畸形 `%ZZ` 容错、Tailwind v4 无效类名检查、`@media print` 单源检查、零 `alert()`、母题数学修复验证。<br>- **`test_frontend_interactions.py`（5 方法）**：零 `jsdom` 纯 Node `vm` Mock DOM + `localStorage` + `fetch` + `FileReader` 沙箱分别验证 `test_pure_helpers`（`parseObjectiveAnswer`、`isMultiChoiceQuestion`、`computeContiguousSections`、`getExtraImages`、`normalizeImgSrc`、`escapeLatexPreservingMath`、`htmlTableToLatex`/`htmlTableToMarkdown`、`stripHtmlToLatex`/`stripHtmlToMarkdown`、`buildPaperLatexDocument`/`buildPaperMarkdownDocument`、`buildDynamicMotherAndVariants`）、`test_quiz_grading_and_delegated_clicks`（单/多选/漏选/未答判分与入错题本）、`test_wrongbook_persistence_export_and_import_validation`（笔记/JSON 导出与超限/畸形导入校验）、`test_composer_slot_interactions_and_swap_race_protection`（原位改分/重排/移除/换一题并发竞态保护）、`test_tab_switching_and_hash_deep_linking`（`switchTab` 与 `#paper=`/`#question=`/`#tab=`）。 | **7 + 5 = 12 个测试方法** |
| **4. ETL 流水线单元测试与封装校验** | `tests/test_pipeline_units.py` | - **Stage 1 解析单元**：`strip_tex_comments`、`parse_balanced_braces`、`convert_enumerate_depth_aware`、`clean_outer_tabular`、`clean_math_segment`、`unwrap_macro_arity`、`split_math_segments`。<br>- **Stage 2 覆写与封装**：`load_json_override`（合法/缺失/损坏）、`stage2_apply_overlays` 4 层优先级与 `category -> allowed_subtags` 自动修复、`--analytics-only` 与 `update_analysis_data.py` 对等性、`build_question_bank.py --help` 与 `build_pipeline.py --help` 一致性、`run_pipeline(..., skip_enrichment=True)` 合成语料端到端构建、`generate_analysis_report.py --out` 与 `--strict-json-check` 验证。 | **13 个测试方法**（M2 新增套件） |
| **5. 组卷预设与 CLI 全分支测试** | `tests/test_composer_and_cli.py` | - **组卷引擎（6 方法）**：`VALID_PRESETS` 全 5 种模板结构、分值守恒与确定性。<br>- **CLI 全分支（13 方法）**：`stats`、`papers`（含 `--format json`）、`search`（含 `--format json --has-image 1`、`--year-min > --year-max`）、`paper`（按 ID、`--year`/`--province`、缺失报错、`text`/`md`/`json` 及 `--output`）、`info`（`text`/`json` 及缺题报错）、`compose`（`md`/`json`、`full_paper`/`topic_drill`、非法参数非零退出）、`BrokenPipeError` 静默退出 `0`、`update_analysis_data.py --help`。 | **19 个测试方法**（M2 扩充 +5 方法） |
| **6. ETL 可复现性与数据完整性** | `tests/test_pipeline_reproducibility.py`<br>`tests/test_data_integrity.py` | - **`test_pipeline_reproducibility.py`（3 方法）**：全仓库 Python `-W error::SyntaxWarning` 编译、遗留脚本与死资产退役确认、`build_pipeline.py --out-dir` 双次构建 DB/JSON 完全一致。<br>- **`test_data_integrity.py`（11 方法）**：SQLite 健康与零 `NULL`/零非法 JSON、零 `\texfigure` 漏提、图片大小写精确对齐、零注释/选项前缀泄露、零 `综合题` 与零孤儿标签、2018–2024 零空解/桩解、`catalog.json`/`gaokao_analysis_data.json` 零漂移、数学勘误回归、5 索引与 FTS5 检索验证。 | **3 + 11 = 14 个测试方法** |
| **7. 全库 KaTeX 渲染管线审计** | `scripts/audit_katex.mjs --fail-on-warnings` | 直接加载 `public/app.js:formatMathHtml()`，扫描全库 `16,273` 题（`71,856` 字段、`415,669` 数学片段）及 `6` 道精编母题，模拟 HTML5 文本节点解析并经 `katex@0.16.11`（`throwOnError: true`）严格编译，要求 `0` 硬错误与 `0` 严格/缺字体警告。 | **CI 阻断级全量扫描**（Node `v22+`） |
| **8. L0–L8 系统级只读校验与修复回归** | `tests/systematic_verifier.py`<br>`tests/verify_audit_remediations.py` | 覆盖 Phase 0–9（DB↔JSON 互锁、XSS 与 4 种定界符平衡、磁盘图片大小写、6,989 道选择题选项与答案规范、全库正分值试卷分值守恒与难度梯度及题号单调、L4 算式与 `\frac` 漏斗、前端单源巡检、L6 临时 HTTP Server 实时接口与安全探针、L7 只读指纹签核与 L8 均分声明核验），以及 20 次实时 `/api/compose` 抽样校验。 | **50 项 L0–L8 系统校验 + 3 项专项回归**（严格只读） |
| **汇总 (`unittest` 全量套件)** | `python3 -m unittest discover -s tests -p "test_*.py" -v` | `27 + 37 + 7 + 5 + 13 + 19 + 11 + 3` | **122 个 `unittest` 方法** |
