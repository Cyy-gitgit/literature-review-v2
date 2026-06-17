---
name: literature-review-v2
description: >-
  Generate a comprehensive, modular academic literature review from a collection of papers.
  Automatically detects paper formats (real PDF, HTML-saved-as-PDF, metadata text files),
  extracts content locally, looks up incomplete papers online via DOI/title,
  searches for latest research in the same field, and produces a bilingual (Chinese + English)
  structured review.
argument-hint: "[folder path containing papers]"
---

# Literature Review Generator v2

Generate a comprehensive, structured academic literature review from a collection of paper files. The skill supports **real PDFs**, **HTML pages saved with .pdf extension** (common when downloading from IEEE Xplore, Springer, Elsevier), and **metadata text files** (Frontiers, MDPI, arXiv plain text).

## Workflow Overview

| Phase | What | Tools |
|-------|------|-------|
| 1 | File Discovery & Classification | `Bash` → Python script |
| 2 | Content Extraction | `Bash` → Python script |
| 3 | Online Enhancement (missing info) | `WebFetch`, `WebSearch` |
| 4 | Latest Research Search | `WebSearch` |
| 5 | Synthesis & Writing | `Write` |

## Prerequisites

- `beautifulsoup4` installed: `pip install beautifulsoup4`
- `pdftotext` (comes with Poppler) for real PDF extraction
- Python 3.8+

## Phase 1: File Discovery & Classification

### Step 1.1: Run classification script

Use `Bash` to run the Python helper script on the provided folder:

```bash
python3 .claude/skills/literature-review-v2/scripts/extract_papers.py <FOLDER_PATH>
```

The script scans the folder recursively, classifies each file by reading the first 200 bytes, and outputs JSON:

```json
{
  "papers": [
    {
      "file_path": "D:/papers/paper.pdf",
      "filename": "paper.pdf",
      "classification": "pdf_real",
      "size_kb": 1234.5
    },
    {
      "file_path": "D:/papers/ieee_paper.pdf",
      "filename": "ieee_paper.pdf",
      "classification": "pdf_html",
      "size_kb": 57.2
    }
  ],
  "total": 6
}
```

### Step 1.2: Review and clean

Review the classification results. Remove non-paper files (e.g., `papers_list.json`, log files, `uninstall_keys.txt`, `extract_papers.py` itself) from the list before proceeding.

**Present to user**: List the discovered files with their classification and sizes. Confirm before proceeding.

### Classification meanings

| Classification | Description |
|---------------|-------------|
| `pdf_real` | Genuine PDF with `%PDF` header — will extract full text |
| `pdf_html` | Web page saved with `.pdf` extension (IEEE/Elsevier style) — extract metadata + abstract from HTML tags |
| `metadata_text` | Text file with `KEY=VALUE` metadata lines (Frontiers/MDPI format) |
| `plain_text` | Plain `.txt` file — read directly |
| `unsupported` | Cannot process — skip with warning |

## Phase 2: Content Extraction

### Step 2.1: Run extraction pipeline

The same Python script already extracts content during Phase 1. Parse the output JSON — each paper now has:

```json
{
  "title": "Paper Title",
  "authors": ["Author A", "Author B"],
  "year": 2025,
  "venue": "Journal/Conference Name",
  "doi": "10.1109/XXX.2025.123456",
  "url": "https://ieeexplore.ieee.org/document/12345/",
  "abstract": "Full abstract text...",
  "keywords": ["keyword1", "keyword2"],
  "full_text": "Full paper text... (may be null for HTML files)",
  "extraction_method": "pdftotext|fitz|html_meta|metadata_text|plain_text",
  "extraction_error": null,
  "completeness": {
    "has_title": true,
    "has_authors": true,
    "has_abstract": true,
    "has_doi": false,
    "has_full_text": false
  }
}
```

### Step 2.2: Assess completeness

For each paper, note which fields are complete and which are missing. Pivot to Phase 3 for any papers where:
- DOI is missing but title is known → can look up
- Abstract is missing or truncated → can fetch from publisher
- Authors are missing but DOI is known → can fetch
- Full text is missing (all `pdf_html` files) → note for review; full text is rarely available for paywalled papers

**Important**: Papers classified as `pdf_html` will typically have abstract + metadata but NOT full text (they are behind the publisher's paywall). This is expected — do NOT flag this as an error. The abstract + metadata is sufficient for review purposes.

**Note on deduplication**: The Python script automatically deduplicates files found via case-insensitive globbing (common on Windows). It also skips non-paper files like `papers_list.json`, extraction scripts, and temporary files. If you see a `plain_text` file alongside a `pdf_real` file with similiar content (e.g., `01_extracted.txt` next to the original PDF), that is a pre-extracted text version — use the one with richer metadata (typically the `pdf_real` or `pdf_html` file) and skip or deprioritise its extracted-text counterpart.

## Phase 3: Online Enhancement

For papers with **incomplete but recoverable** metadata, look up additional information online. Use this strategy per paper:

### Strategy A: DOI Lookup (preferred)

If the paper has a DOI:
1. Use `WebFetch` on `https://doi.org/<DOI>` — this redirects to the publisher's page (IEEE Xplore, Springer, Elsevier, etc.)
2. Extract: full abstract, author affiliations, keywords, citation count if available
3. Update the paper's records with the new information

**Edge case**: If `doi.org` redirect fails (timeout/error), fall back to Strategy B.

### Strategy B: Title Search (fallback)

If no DOI or DOI lookup failed:
1. Use `WebSearch` with the paper's **full title** + **first author name** as query
2. From search results, identify the most likely publisher page (look for ieeexplore.ieee.org, link.springer.com, sciencedirect.com, mdpi.com, etc.)
3. Use `WebFetch` on the publisher page to extract abstract and metadata
4. Update the paper's records

### Strategy C: Skip

If a paper has a sufficiently complete record (title, abstract, authors, year, venue all present), optionally skip the online lookup to save time. The user can request deep lookup for specific papers if needed.

### Rate Limiting

After every 2-3 online lookups, take a brief pause (process other papers, review results, etc.) to avoid triggering rate limits on publisher websites.

### Tracking

Keep a log of which papers were enhanced online:

```json
{
  "file": "paper_filename.pdf",
  "online_status": "enhanced|unchanged|failed",
  "fields_added": ["abstract_full", "keywords", "affiliations"],
  "source": "doi.org lookup"
}
```

## Phase 4: Latest Research Search

### Step 4.1: Identify core research themes

Analyze the complete paper collection. Identify 2-5 core research themes/topics. For example, from a set of oil scheduling papers:
- Theme A: Refined oil secondary distribution optimization
- Theme B: Deep reinforcement learning for industrial scheduling
- Theme C: Pipeline pump scheduling optimization
- Theme D: Safety-constrained supply chain optimization

### Step 4.2: Search for latest research

For each identified theme, generate a targeted search query and use `WebSearch` to find **the most recent research** (2025–2026). Focus on:
- Papers that extend or build upon the reviewed papers' approaches
- Papers from the same research groups (follow-up work)
- Papers that apply newer methods (e.g., foundation models, new RL algorithms)
- Survey/review papers that summarize the field

**Per search**: extract the top 5–8 most relevant results. For each, record:
- Title, authors, year, venue
- Key finding (from snippet)
- How it relates to the reviewed papers (supports, extends, challenges, or diverges)

### Step 4.3: Organize findings

Categorize the latest research into:

1. **Direct extensions** — papers that continue the line of work in the reviewed collection
2. **Methodological advances** — new techniques applicable to the same problems
3. **New application areas** — the reviewed methods applied to different domains
4. **Divergent approaches** — alternative methods that challenge the reviewed papers' assumptions

## Phase 5: Synthesis & Writing

### Step 5.1: Write the review

Write the complete literature review to `literature-review-summary.md` in the working directory, using the following structure. **Present the full content to the user as well.**

```markdown
# 文献综述 Literature Review：<研究主题英文>

## 1. 摘要 | Executive Summary

<300-500字的中英文双语综述摘要>
<概括：综述了多少篇文献、时间跨度、核心主题、主要方法论>
<2-3句凝练该领域的研究状态>

## 2. 文献总览 | Overview Table

| # | Title | Authors | Year | Venue | Method | Topic |
|---|-------|---------|------|-------|--------|-------|
| 1 | ... | ... | 2025 | ... | ... | ... |

## 3. 各文献详细摘要 | Individual Paper Summaries

### 3.1 论文名称（年份）

**英文标题** / **中文译名**

- **研究问题** Research question: ...
- **方法论** Methodology: ...
- **核心创新点** Key innovation: ...
- **主要发现** Findings: ...
- **局限性** Limitations: ...
- **数据提取说明**: [full text / abstract only / online enhanced]

> 注：以上中文摘要由系统生成，英文摘要提取自原文。

...

## 4. 主题分析 | Thematic Analysis

### 4.1 <主题一>

<整合各文献在该主题下的贡献，2-3段>

### 4.2 <主题二>

...

### 4.3 方法学聚类

<按方法论分组分析：数学规划类、强化学习类、数据驱动类等>

## 5. 研究缺口 | Research Gaps

### 5.1 <缺口一>

<描述该缺口、来自哪些文献的证据、对该领域的重要性>

### 5.2 <缺口二>

...

## 6. 最新研究动态 | Latest Research Context (2025–2026)

<基于 Phase 4 的搜索结果，将本综述的文献集合与最新研究前沿联系起来>

### 6.1 直接延续性研究

### 6.2 方法论新进展

### 6.3 新兴方向

## 7. 未来研究方向 | Future Research Directions

基于研究缺口和最新进展，提出3-5个具体可操作的研究方向。

### 7.1 <方向一>

- **研究问题**: ...
- **建议方法**: ...
- **预期贡献**: ...

...

## 8. 结论 | Conclusion

<简短总结该领域的现状和未来走向>

## 附录：数据提取说明 | Appendix: Extraction Notes

| 文件名 | 分类 | 提取方式 | 在线补全 | 说明 |
|--------|------|---------|---------|------|
| paper1.pdf | pdf_html | HTML meta | Yes | 仅有摘要 |
| paper2.pdf | pdf_real | pdftotext | No | 全文已提取 |
```

### Guidelines

- **Accuracy**: Only state facts explicitly supported by the extracted content. Do NOT fabricate methodology details, numerical results, or details not present in the source. For papers where only the abstract was available (html_meta), clearly note this.
- **Language**: Bilingual — each section has Chinese heading followed by English. Individual summaries should have key info in both languages.
- **Citations**: Use short-name citation style, e.g., "Li et al. (2020)". For papers without author info, use the paper title.
- **Cross-references**: Explicitly connect papers to each other where relevant.
- **Depth**: Individual summaries 1–2 paragraphs each. Thematic analysis 2–3 paragraphs per theme. Research gaps 3–5 items. Future directions 3–5 proposals.

### Step 5.2: Output

Write the review to `literature-review-summary.md` using the `Write` tool, and present the full text to the user in the response.
