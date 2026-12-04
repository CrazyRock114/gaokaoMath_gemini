# GaokaoMath: Panoramic Digital Question Bank & Analytics Platform for Chinese Gaokao Mathematics (1952–2026)

<p align="center">
  <a href="README.md">简体中文</a> · <a href="README_EN.md">English</a> · <a href="README_JA.md">日本語</a>
</p>

> 📚 **75-year span (1952–2026), 64 exam years, covering national exams and 32 provincial/national exam units**  
> 🔢 **775 structured exam papers** (**734** Regular Gaokao + **41** Spring Gaokao) · **16,273 atomic questions** · **10 canonical knowledge domains** (`0` uncategorized items)  
> ✅ **16,273 / 16,273 (100.00%) full step-by-step solutions** · **2,637 stem/option-illustrated questions + 219 solution-illustrated questions** (`4,667` figure assets; all `415,669` math segments verified with `katex@0.16.11` with `0` errors & `0` warnings)  
> 🚀 **Zero third-party Python dependencies (stdlib-only)** · Full paper reader with interactive 120-min timed grading, multi-filter CJK substring explorer, zero-cost DB-driven Variant Studio, Pro Paper Composer, local Wrong-Question Notebook, and 75-year + 32-province analytics dashboard

---

## 🌟 Core Features

1. **Full Paper Reader & Interactive Timed Mock Quiz**:
   - Browse all 775 papers (1952–2026) across 32 provinces and 6 tracks, switching seamlessly between **Student Exam Mode** and **Teacher Annotated Mode**.
   - Built-in **120-minute mock-exam countdown timer**, clickable MCQ answering, **instant auto-grading** with score/accuracy breakdown, and one-click addition of missed items to the Wrong-Question Notebook.
   - Multi-format export: **Print / PDF**, **XeLaTeX (`.tex`)**, and **clean Markdown (`.md`)**.
2. **Multi-Dimensional Question Explorer & Substring Search**:
   - Combine filters across year range, all 32 provinces, all 6 tracks (including `文理同卷`), **10 canonical math domains**, section/question type (including `单选题`, `多选题`, `填空题`, `解答题`, `选考`, `附加`), section-relative difficulty (`基础` 35.1% / `中档` 45.6% / `压轴` 19.3%), image presence, and 4 sort modes.
   - Runtime keyword search executes escaped SQLite `LIKE` substring matching across `body`, `solution`, `answer`, `subtags_json`, and `paper_name` for 100% CJK & LaTeX symbol recall (while `gaokao_math.db` also includes the `unicode61` `questions_fts` FTS5 index, and `build_keyword_filter()` retains a `trigram` FTS5 branch); frontend uses math-delimiter-first escaping (`formatMathHtml()`) plus a strict HTML allowlist sanitizer (eliminating XSS and `<b`/`<p`/`<i` inequality corruption).
3. **Curated Variant Studio (Question-Bank-Driven, `$0` Runtime Cost)**:
   - All 16,273 questions carry tailored structured adaptation blueprints in `adaptation_json` (`adaptable_parameters`, `variation_strategies`, `core_invariants`).
   - Ships with symbolically verified 4-dimension variants (parameter isomorphism, inverse inquiry, real-world modeling, advanced extension) for flagship recent New Gaokao mother problems, plus side-by-side comparison printing.
   - *Honest positioning*: No live paid LLM API is called at runtime (`$0` runtime cost, zero LLM hallucination risk). For optional offline batch pre-generation or teacher BYOK architecture & token cost models, see [docs/LLM_ADAPTOR_COST_ANALYSIS.md](docs/LLM_ADAPTOR_COST_ANALYSIS.md).
4. **Pro Paper Composer Engine (`gaokao_core/composer.py`)**:
   - Shared by Web UI and CLI with **5 standardized presets**:
     - **New Gaokao 19-Question Standard (`new_gaokao_standard`, 150 pts)**: defaults strictly to `track='新高考'` with complete answers/solutions, twin-deduplication, and exact `8×5 + 3×6 + 3×5 + 13+15+15+17+17 = 150` scoring.
     - **High-Order Capstone Drill (`high_order_focus`)**: strictly `difficulty='压轴'`.
     - **Historical Full Paper (`full_paper`)**: exact paper restoration by `paper_id` or year.
     - **Timed Objective Sprint (`timed_objective`, 14 Qs / 73 pts / 40 min)**.
     - **Topic Drill (`topic_drill`, 4–15 Qs)** by domain and difficulty.
   - Supports HTML5 **drag-and-drop & up/down reordering**, inline per-question score editing with live 150-pt target tracking, one-click **"Swap Similar" (`/api/question/similar`)**, and **Print/PDF, XeLaTeX (`.tex`), and Markdown (`.md`)** export.
5. **Personal Wrong-Question Notebook**:
   - Persisted in browser `localStorage` with error-reason tags, personal notes, **JSON backup export/import**, and **one-click consolidation paper generation** straight into the Composer.
6. **75-Year Longitudinal & 32-Province Analytics Dashboard**:
   - Driven by zero-drift `analysis/gaokao_analysis_data.json`: interactive **1952–2026 knowledge-domain evolution chart (`year_trends`)**, **32-province exam-scale heatmap (`province_distribution`, click any province to inspect its papers)**, strictly `track='新高考'` core-pillar average score chart (`函数与导数` 27.1 > `平面解析几何` 26.0), category doughnut, and 6-province style radar.
7. **Modern UX**:
   - Single unified frontend in `public/`, responsive mobile navigation, system-aware **Dark Mode**, and shareable **URL hash deep links** (`#paper=...`, `#question=...`, `#tab=...`).

---

## 📄 Key Reports & Architecture Docs

| Document | Description |
| :--- | :--- |
| [analysis/GAOKAO_MATH_COMPREHENSIVE_ANALYSIS.md](analysis/GAOKAO_MATH_COMPREHENSIVE_ANALYSIS.md) | 1952–2026 Gaokao Mathematics Comprehensive Analysis Whitepaper (100% SQL-generated from `gaokao_math.db`) |
| [generated_paper_demo.md](generated_paper_demo.md) | Deterministic 19-question / 150-pt New Gaokao demo paper (`--seed 2026 --with-answers`, complete solutions & valid local figure links) |
| [docs/FREE_HOSTING_CDN_SOLUTIONS.md](docs/FREE_HOSTING_CDN_SOLUTIONS.md) | Free hosting, image CDN & China-accessible architecture options (Vercel baseline diagnosis + 4 `$0` tiers: split assets repo, Cloudflare R2, SQLite WASM `sql.js-httpvfs`, domestic cloud) |
| [docs/LLM_ADAPTOR_COST_ANALYSIS.md](docs/LLM_ADAPTOR_COST_ANALYSIS.md) | Question-bank vs LLM API adaptation architectures & detailed token/DAU cost models (incl. offline 3,000-variant batch pre-generation + SymPy verification) |

---

## 💻 Quick Start, CLI & Deployment

### 1. Run Locally (Python 3.10+, Zero pip Dependencies)

```bash
# Binds 127.0.0.1 by default; specify port or let it pick the first available port from 8080
python3 server.py --port 8088

# Optional: expose on LAN
python3 server.py --host 0.0.0.0 --port 8088

# View all CLI flags
python3 server.py --help
```

Open `http://127.0.0.1:8088` in your browser.

### 2. Command-Line Interface (`scripts/gaokao_cli.py`)

Shares `gaokao_core` with the web server across **6 subcommands**:

```bash
# Database overview stats
python3 scripts/gaokao_cli.py stats

# List papers with filters
python3 scripts/gaokao_cli.py papers --year 2026 --track 新高考

# View or export a full paper (text / md / json)
python3 scripts/gaokao_cli.py paper P-2026-national_paper_1 --with-answers --format md

# Multi-filter question search
python3 scripts/gaokao_cli.py search --keyword 极值点偏移 --category 函数与导数 --limit 10

# Inspect a single question by UID
python3 scripts/gaokao_cli.py info GK-2026-national_paper_1-01

# Compose a reproducible paper (5 presets, --seed, --with-answers, --format md|json)
python3 scripts/gaokao_cli.py compose \
  --preset new_gaokao_standard --seed 2026 --with-answers \
  --output generated_paper_demo.md
```

### 3. Vercel Serverless Deployment

Pre-configured for **Vercel Serverless Functions** (`api/index.py`, `vercel.json`, `.vercelignore`). Excluding PDFs, LaTeX sources, images, and build overrides keeps the deployment bundle at **~55.0 MB raw (~15.6 MB gzip)**, comfortably inside Vercel's 250 MB function limit. See [docs/FREE_HOSTING_CDN_SOLUTIONS.md](docs/FREE_HOSTING_CDN_SOLUTIONS.md) for zero-cost Cloudflare R2, SQLite WASM, and mainland-China acceleration upgrades.

---

## 🔌 REST API Reference

All endpoints query SQLite strictly read-only (`?mode=ro&immutable=1`), support `HEAD` (RFC 9110 zero-body) and `OPTIONS` CORS preflight, and enforce bounded pagination (`limit <= 100`), a 64 KB POST body cap, ETag/304 caching on static JSONs, and clean JSON error responses:

| Method & Endpoint | Purpose | Key Query / Body Parameters |
| :--- | :--- | :--- |
| `GET /api/health` | Health check & live DB counts | — |
| `GET /api/stats` / `GET /api/analysis` | Synced 75-year analytics JSON (`ETag` / `304`) | `If-None-Match` header |
| `GET /api/catalog` | Full paper catalog & dynamic filter metadata | `If-None-Match` header (`ETag` / `304`) |
| `GET /api/papers` | List/paginate exam papers | `year`, `province`, `track`, `keyword`, `limit`, `offset` |
| `GET /api/paper` (alias `/api/paper_detail`) | Full paper metadata & all questions | `paper_id` or `id` (e.g., `P-2026-national_paper_1`) |
| `GET /api/questions` | Multi-filter & escaped `LIKE` substring search (`uid` triggers exact single-UID lookup) | `keyword`, `year`, `year_min`, `year_max`, `province`, `track`, `section`, `section_group`, `question_type`, `category`, `difficulty`, `has_image`, `paper_id`, `uid`, `sort`, `limit`, `offset` |
| `GET /api/question` | Single question detail by UID | `uid` (e.g., `GK-2026-national_paper_1-01`) |
| `GET /api/question/similar` (alias `/api/similar`) | Fetch a similar replacement question ("Swap") | `uid`, `exclude` (comma-separated or repeated UIDs), `seed` |
| `POST /api/compose` | Smart paper composition (5 presets) | JSON: `preset`, `seed`, `year`, `paper_id`, `paper_name`, `province`, `category`, `difficulty`, `count`, `paper_title`, `allow_old_syllabus` |

---

## 🏗️ Repository Layout, Reproducible Build & CI

```text
GaokaoMath/
├── gaokao_core/                  # Stdlib-only shared core (RO DB, serializer, repository, composer)
├── api/index.py                  # Vercel API-only Serverless entry point
├── server.py                     # Local multi-threaded read-only HTTP server
├── public/                       # Single unified frontend (index.html, app.js, style.css)
├── question_bank/
│   ├── gaokao_math.db            # SQLite DB (54.2 MB, 5 indexes + FTS5 + 100% solutions)
│   ├── catalog.json              # Paper catalog & complete filter metadata
│   └── audit_labels/             # Curated category audit labels
├── analysis/
│   ├── gaokao_analysis_data.json # Zero-drift analytics JSON
│   └── GAOKAO_MATH_COMPREHENSIVE_ANALYSIS.md  # SQL-generated whitepaper
├── data_overrides/               # Declarative base + enrichment JSON overlays
├── latex_source/                 # Paper .tex sources, 4,347 figures (img/) & 320 TikZ (img_repaint/)
├── 普通高考/ & 春季高考/          # 777 archival official PDF papers (736 regular + 41 spring)
├── scripts/
│   ├── build_pipeline.py         # Authoritative 3-stage deterministic ETL rebuild
│   ├── generate_analysis_report.py # Data-driven whitepaper generator
│   ├── gaokao_cli.py             # CLI search & paper composition tool
│   └── audit_katex.mjs           # Full-corpus katex@0.16.11 strict math validator
├── tests/                        # Strictly read-only unittest suite
├── docs/                         # Hosting/CDN & LLM Adaptor cost proposals
└── .github/workflows/ci.yml      # GitHub Actions CI workflow
```

### Deterministic Rebuild & Testing

```bash
# Rebuild DB, catalog.json, and analytics JSON deterministically (supports --out-dir for dry-runs)
python3 scripts/build_pipeline.py

# Regenerate the comprehensive whitepaper with strict DB-vs-JSON drift check
python3 scripts/generate_analysis_report.py --strict-json-check

# Full read-only verification suite (matches .github/workflows/ci.yml)
python3 -W error::SyntaxWarning -m py_compile server.py api/index.py gaokao_core/*.py scripts/*.py tests/*.py
node --check public/app.js
npm ci && node scripts/audit_katex.mjs --fail-on-warnings
python3 -m unittest discover -s tests -p "test_*.py" -v
```

> **Archival PDF vs Structured DB Note**: The archive directories hold **777 official PDFs** (`736` Regular + `41` Spring), while `gaokao_math.db` indexes **775 structured papers** (`734` Regular + `41` Spring). The remaining 2 files (`普通高考/1994/1994旧科目组文.pdf` and `1994旧科目组理.pdf`) are pure image-scanned PDFs with zero embedded text; they are preserved as archival PDFs and documented transparently in `data_overrides/base/papers.json` rather than ingested via unverified OCR.

---

## 📜 Historical Reference: Gaokao — National Unified *Examination* for Admissions to General *Higher* Education Institutions (Mathematics)

*(Since 1991, books about the Gaokao published by the State Education Commission—the predecessor of the Ministry of Education—have consistently used this full official name. Everything below refers specifically to mathematics and is preserved from the upstream historical archive.)*

<details>
  <summary><b>1. History of Gaokao Reform</b></summary>

  - 1952: The unified Gaokao system was established
  - 1952–1957: Debate over provincial versus national examinations under the unified Gaokao system
  - 1958: Provinces set their own examinations
  - 1959–1965: Nationally unified papers
  - 1966–1976: The Gaokao was suspended
  - 1977: The Gaokao was reinstated; provinces set their own examinations *because of exceptional circumstances*
  - 1978–1984: Nationally unified papers
  - 1985: Shanghai began setting its own papers, and Guangdong launched the ***standardization*** reform
  - 1986–1990: The standardization reform continued to expand
  - 1991: Guangdong returned to the national paper, and the Three-South Pilot began
  - 1992: The Three-South Pilot continued
  - 1993: The Three-South Pilot ended, and the 3+2 model began
  - 1994: The 3+2 model continued to expand
  - 1995: Nationwide adoption of the 3+2 model was completed
  - 1996: The 3+2 model and the Shanghai model coexisted
  - 1997: Tianjin, Shanxi, and Jiangxi launched the ***new curriculum*** reform
  - 1998: The new curriculum reform continued
  - 1999: Guangdong launched the 3+X reform
  - 2000: Guangdong adjusted the 3+X model
  - 2001: Henan joined the 3+X model
  - 2002: Beijing began setting its own papers; Jiangsu and Guangxi joined 3+X; the 3+X reform was completed
  - 2003: Liaoning joined the pilot
  - 2004: Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, and Zhejiang began setting their own papers; the ***new curriculum standards*** reform began
  - 2005: Shandong and Jiangxi began setting their own papers; the new curriculum reform was completed
  - 2006: Anhui, Sichuan, and Shaanxi began setting their own papers
  - 2007–2009: The Ministry of Education set separate papers for Hainan and Ningxia; the new curriculum standards reform continued
  - 2010: The Hainan and Ningxia papers ended and were incorporated into the New Curriculum Standards paper
  - 2011–2013: The new curriculum standards reform continued
  - 2014: The new curriculum standards reform continued, and the ***New Gaokao*** reform began
  - 2015: The new curriculum standards reform was completed; Jiangxi and Liaoning stopped setting their own papers
  - 2016: Chongqing, Fujian, Guangdong, Hubei, Hunan, Anhui, and Shaanxi stopped setting their own papers
  - 2017: Sichuan stopped setting its own papers
  - 2018: Shandong stopped setting its own papers
  - 2019: The New Gaokao reform continued
  - 2020: The national New Gaokao papers appeared
  - 2021: Jiangsu stopped setting its own papers
  - 2022: The New Gaokao reform continued
  - 2023: Zhejiang stopped setting its own papers
  - 2024: The New Gaokao reform continued
  - 2025: The New Gaokao reform was completed

</details>

<details>
  <summary><b>2. Detailed Papers by Year</b></summary>

  - 1952–1957: National paper
  - 1958: The central government delegated examination-setting authority. The total number of papers is unknown; 12 sets have currently been collected:
    - Beijing, Shanghai, Fujian, and Anhui (sourced online; authenticity uncertain); Heilongjiang-Jilin-Liaoning, Hubei, Hunan, Jiangsu, Sichuan, Yunnan, Hebei, and Guangdong; plus one paper from an unidentified region
  - 1959–1965: National paper
  - 1966–1976: —
  - 1977: Because time was limited, examination-setting authority was delegated. The total number of papers is unknown; the collection currently includes:
    - Papers from 29 provincial-level administrative regions; Zhuzhou, Hunan; Baise, Guangxi; Nantong, Jiangsu; and some regional preliminary examinations, including papers from administrative regions in Heilongjiang and Jiangsu
  - 1978–1984: National paper
  - 1985–1990: Shanghai paper, Guangdong paper, and national paper
  - 1991–1992: Shanghai paper, national paper, and the Hunan-Hainan-Yunnan paper
  - 1993–1994: Shanghai paper and papers for the new and old subject groups
  - 1995–1998: Shanghai paper and national paper
  - 1999: Guangdong paper, Shanghai paper, and national paper
  - 2000: Guangdong paper, Shanghai paper, and new/old curriculum papers
  - 2001: Guangdong-Henan paper, Shanghai paper, and national new/old curriculum papers
  - 2002: Beijing paper; Guangdong-Henan-Jiangsu-Guangxi paper; Shanghai paper; and national new/old curriculum papers
  - 2003: Liaoning, Jiangsu, Guangdong-Guangxi, Henan, Beijing, and Shanghai papers; and national new/old curriculum papers
  - 2004: Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; National Papers I, II, and IV; and the Old Curriculum paper (also known as National Paper III)
  - 2005: Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; and Syllabus Papers I, II, and III
  - 2006: Anhui, Shaanxi, Sichuan, Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; and Syllabus Papers I and II
  - 2007: Anhui, Shaanxi, Sichuan, Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; New Curriculum Standards paper; and Syllabus Papers I and II
  - 2008: Anhui, Shaanxi, Sichuan, Postponed Examination Region, Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; New Curriculum Standards paper; and Syllabus Papers I and II
  - 2009–2010: Anhui, Shaanxi, Sichuan, Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; New Curriculum Standards paper; and Syllabus Papers I and II
  - 2011–2012: Anhui, Shaanxi, Sichuan, Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; New Curriculum Standards paper; and Syllabus paper
  - 2013–2014: Anhui, Shaanxi, Sichuan, Jiangxi, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Liaoning, Tianjin, Zhejiang, Beijing, and Shanghai papers; New Curriculum Standards Papers I and II; and Syllabus paper
  - 2015: Anhui, Shaanxi, Sichuan, Shandong, Chongqing, Fujian, Guangdong, Hubei, Hunan, Jiangsu, Tianjin, Zhejiang, Beijing, and Shanghai papers; and National Papers I and II
  - 2016: Sichuan, Shandong, Jiangsu, Tianjin, Zhejiang, Beijing, and Shanghai papers; and National Papers I, II, and III
  - 2017: Shandong, Jiangsu, Tianjin, Zhejiang, Beijing, and Shanghai papers; and National Papers I, II, and III
  - 2018–2019: Jiangsu, Tianjin, Zhejiang, Beijing, and Shanghai papers; and National Papers I, II, and III
  - 2020: Jiangsu, Tianjin, Zhejiang, Beijing, and Shanghai papers; National Papers I, II, and III; and New Gaokao Papers I and II
  - 2021–2022: Tianjin, Zhejiang, Beijing, and Shanghai papers; National Papers A and B; and New Gaokao Papers I and II
  - 2023: Tianjin, Beijing, and Shanghai papers; National Papers A and B; and New Gaokao Papers I and II
  - 2024: Tianjin, Beijing, and Shanghai papers; national paper; and New Gaokao Papers I and II
  - 2025–2026: Tianjin, Beijing, and Shanghai papers; National Papers I and II

***Terminology (for consistency, these names may differ from mainstream usage and from *Test Paper Analysis*):***
- **National paper**: When two curriculum standards coexisted, the earlier set of *unified* Gaokao questions; when only one standard existed, the *unified* Gaokao questions
- **New Curriculum paper / Syllabus paper**: Unified Gaokao questions based on the 1996 curriculum standards (syllabus)
  - From 2000 to 2004, it was called the New Curriculum paper in contrast with the Old Curriculum
  - From 2005 to 2014, it was called the Syllabus paper in contrast with the New Curriculum Standards paper
- **Old Curriculum paper**: When a New Curriculum paper existed, the other unified Gaokao questions, based on the 1986 curriculum standards
- **New Curriculum Standards paper**: Unified Gaokao questions based on the 2003 curriculum standards
- **New Gaokao paper**: Unified Gaokao questions based on the 2017 curriculum standards

</details>

<details>
  <summary><b>3. Whether Liberal-Arts and Science Mathematics Papers Were Identical by Region and Year</b></summary>

  *(Papers with different requirements are still counted as the same paper, as in 1978. Place names without commas shared one paper.)*

  - 1952–1957: Same paper
  - 1958: All collected papers used the same paper for both tracks
  - 1959–1965: Same paper
  - 1977: Anhui, Beijing, Fujian, Guangxi, Baise in Guangxi, Inner Mongolia, Shanghai, and Xinjiang used separate papers; all others used the same paper
  - 1978: Same paper
  - 1979–1986: All used separate liberal-arts and science papers
  - 1987–1990: The national paper was split; Shanghai used the same paper
  - 1991–1992: The national paper was split; Shanghai and the Three-South regions used the same paper
  - 1993: Shanghai used the same paper; all others were split
  - 1994: Shanghai's old-textbook paper was the same; all others were split
  - 1995–1998: Separate papers
  - 1999–2000: Guangdong used the same paper; all others were split
  - 2001: Guangdong and Henan shared the same paper; all others were split
  - 2002: Guangdong, Henan, Jiangsu, and Guangxi shared the same paper; all others were split
  - 2003: Guangdong-Guangxi, Henan, Jiangsu, and Liaoning each used the same paper for both tracks; all others were split
  - 2004–2005: Guangdong, Jiangsu, and Liaoning used the same paper; all others were split
  - 2006: Guangdong and Jiangsu used the same paper; all others were split
  - 2007–2016: Jiangsu used the same paper; all others were split
  - 2017–2019: Jiangsu, Shanghai, and Zhejiang used the same paper; all others were split
  - 2020–2024: The national paper was split; all others used the same paper
  - 2025–2026: All used the same paper

</details>

<details>
  <summary><b>4. Evolution of Curriculum Standards and Syllabi Since 1952</b></summary>

  1. 1952 *Secondary School Mathematics Teaching Syllabus* (draft; revised in 1954 and 1956)
  2. 1963 *Mathematics Teaching Syllabus for Full-Time Secondary Schools* (draft)
  3. 1978 *Secondary School Mathematics Teaching Syllabus for Full-Time Ten-Year Schools* (trial draft)
  4. 1982 *Mathematics Teaching Syllabus for Full-Time Six-Year Key Secondary Schools* (consultation draft)
  5. 1983 *Senior High School Mathematics Teaching Outline* (draft)
  6. 1986 *Mathematics Teaching Syllabus for Full-Time Secondary Schools* (revised in 1990 and 1994)
  7. 1996 *Mathematics Teaching Syllabus for Full-Time General Senior High Schools* (for trial use; revised in 2000 and 2002)
  8. 2003 *General Senior High School Mathematics Curriculum Standards* (experimental)
  9. 2017 *General Senior High School Mathematics Curriculum Standards* (revised in 2020 and 2025 [unpublished])

</details>

<details>
  <summary><b>5. Sources for Selected Questions and Examination Information</b></summary>

<details>
  <summary><b>1. Publications (ISBN-10 converted to ISBN-13)</b></summary>

<ul>
<li>《上海市高考试卷集 数学 1990-2003》 ISBN: 9787208049062</li>
<li>《1950-1965高考数学题解 —附数学竞赛题解（1978）》, mathematics groups of Baoding No. 1 and No. 3 Middle Schools, no ISBN</li>
<li>《2000~2003年 全国及各省市高考数学试题及解答》 ISBN: 9787560399911</li>
<li>《1977年各省、市、自治区 高考数学题解汇编》, Wuzhou Teaching Research Office, no ISBN</li>
<li>《1977年全国各省市自治区高等学校招生 数学试题解答汇编》, mathematics-materials editorial group of the Education Bureau of Pixian County, Jiangsu, no ISBN</li>
<li>《1951-1979 全国历届高考数学题解》, Hebei People's Publishing House, no ISBN</li>
<li>《全国高等学校招生数学试题及解答 1977年、1950年-1965年》, Department of Mathematics, Kunming Normal College, no ISBN</li>
<li>《1977年各省市高考数学题解》, Nanchang No. 19 Middle School, Jiangxi, no ISBN</li>
<li>《1949-1979 全国历届高考试题及解答（数学）》, Xinlei Publishing House, no ISBN</li>
<li>《数学试题解 1978》, Shanxi University, no ISBN</li>
<li>《'78-'91 中国高考数学试题汇析》 ISBN: 9787532027613</li>
<li>《高考文献 上》 ISBN: 9787040126716</li>
<li>《高考文献 下》 ISBN: 9787040126723</li>
<li>《中国高考史论述》 ISBN: 9787216048873</li>
<li>《新中国高考史》 ISBN: 9787211058914</li>
<li>《历史拐点 广东高考30年》 ISBN: 9787536135765</li>
<li>《中国高考事略》 ISBN: 9787574801875</li>
<li>The 《中国高考真题全编》, 《全国及各省市高考试题全解》, and 《中国教育考试年鉴》 series</li>
<li>《数学通报》 ISSN: 05831458</li>
<li>《数学教学》 ISSN: 04887387</li>
<li>《数学教学通讯》 ISSN: 10018875</li>
<li>《数学通讯》 ISSN: 04887395</li>
<li>《中学数学教学参考》 ISSN: 10022171</li>
<li>《数学教学研究》 ISSN: 16710452</li>
<li>《教学与研究（数学）》 ISSN: 10036407</li>
<li>《上海中学数学》 ISSN: 16727495</li>
<li>《中国考试》 ISSN: 10058427</li>
</ul>

</details>

<details>
  <summary><b>2. Electronic Resources</b></summary>

<ul>
<li><a href="https://www.zxxk.com">ZXXK</a></li>
<li><a href="http://www.trgroup.com.cn">Tianren Newspaper Group</a></li>
<li><a href="https://www.zqy.com">Zhengque Education Cloud</a></li>
<li><a href="https://edu.sina.com.cn">Sina Education</a></li>
<li><a href="https://www.eol.cn">China Education Online</a></li>
<li><a href="https://www.edu.cn">China Education and Research Network</a></li>
<li><a href="https://fz.wanfangdata.com.cn/">Wanfang Database of Chinese Local Gazetteers</a></li>
</ul>

</details>

<details>
  <summary><b>3. Individual Compilations</b></summary>

<ul>
<li>Liu Wei's 《1977—2025高考数学真题全编》 (the primary reference; WeChat official account: 劢思数学; WeChat ID: gh_e0ffa704d298)</li>
<li>The 1958 Anhui Gaokao paper compiled by Zhou Yingye</li>
<li>The 2020 Shanghai Spring Examination paper compiled by Zhang Ruibing</li>
</ul>

</details>

**Thanks Also Go to Sources That Could Not Be Identified**

</details>

<details>
  <summary><b>6. Collection Inclusion Criteria & Known Missing Papers</b></summary>

  **1. Inclusion Criteria**
  - General undergraduate institutions could participate in admissions (not direct single-institution recruitment)
  - Open to all **general senior high school** students
  - Spring Gaokao papers must have difficulty comparable to the **same year's** regular Gaokao (excluding vocational/junior-college exams)

  **2. Known Missing Papers**
  - **Regular Gaokao**: remaining 1958 regional papers; 1977 Zhejiang preliminary paper; any unconfirmed 1977 regional sets
  - **Spring Gaokao**: 2003 Anhui liberal-arts spring paper; 2002 Inner Mongolia spring paper

  **3. Alternative & Preliminary Papers**
  - **Alternative (backup) papers** are excluded regardless of whether they were used (the 2008 Sichuan postponed-examination paper is not an alternative paper).
  - Preliminary examination papers are excluded except for 1977 (following [this study](https://doi.org/10.13397/j.cnki.fef.2023.05.010)).

</details>

---

## 🤝 Attribution, Upstream Projects & License

- **This Repository**: `CrazyRock114/gaokaoMath_gemini` — builds the structured SQLite question bank, deterministic 3-stage ETL pipeline, 100% solution backfill, Web reader/quiz/composer/analytics platform, CLI, and CI suite on top of open community archives.
- **Upstream Credits**:
  - Historical PDF exam archive (`普通高考/`, `春季高考/`) and Gaokao reform chronicle originate from upstream archive maintainer `deekur` (see also [deekur/gaokao-system](https://github.com/deekur/gaokao-system)).
  - Structured LaTeX transcriptions and redrawn TikZ figures (`latex_source/`) originate from [DxAThing/Gaokao-Math-Problems-Compilation](https://github.com/DxAThing/Gaokao-Math-Problems-Compilation).
- **Contributions & Errata**: Please submit errata, solution improvements, or bug reports via **GitHub Issues / Pull Requests** on this repository (archival PDF naming convention: `(Spring)+year+paper_type+(track)+(prelim)+(province).pdf`).
- **Copyright & Licensing**:
  - Original exam questions come from publicly available publications and examination authorities; copyright of original exam items remains with their respective setters/publishers.
  - Archive compilations and derivative dataset/documentation artifacts in this repository are licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (see [LICENSE](LICENSE)). Reuse must retain attribution links to this repository and upstream sources, preserve the license notice, and indicate modifications.
