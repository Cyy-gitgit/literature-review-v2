#!/usr/bin/env python3
"""
extract_papers.py — PDF/HTML/Text paper content extractor for literature-review-v2 skill.

Usage:
    python extract_papers.py <folder_path>

Scans the folder recursively, classifies each file, extracts content,
and outputs a JSON array of paper objects to stdout.

Classification:
  - pdf_real    : starts with %PDF (genuine PDF)
  - pdf_html    : starts with <!DOCTYPE or <html or APM_DO_NOT_TOUCH (web page saved as PDF)
  - metadata_text: starts with KEY=VALUE pattern (Frontiers, MDPI, etc.)
  - plain_text  : .txt extension
  - unsupported : other

Output per paper:
  {
    "file_path": "absolute path",
    "filename": "base name",
    "classification": "pdf_real|pdf_html|metadata_text|plain_text|unsupported",
    "size_kb": 123.4,
    "title": "...",
    "authors": ["..."],
    "year": 2025,
    "venue": "...",
    "doi": "...",
    "url": "...",
    "abstract": "...",
    "keywords": ["..."],
    "full_text": "...",
    "completeness": {
      "has_title": bool, "has_authors": bool, "has_abstract": bool,
      "has_doi": bool, "has_full_text": bool
    }
  }
"""

import glob
import json
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

# ── File Classification ──────────────────────────────────────────────────────

def classify_file(path: str) -> str:
    """Read first 200 bytes and classify the file format."""
    try:
        with open(path, 'rb') as f:
            header = f.read(200)
    except (PermissionError, OSError):
        return 'unsupported'

    if not header:
        return 'unsupported'

    # Strip BOM and whitespace for detection
    text_part = header.decode('utf-8', errors='replace').strip()

    if header.startswith(b'%PDF'):
        return 'pdf_real'

    if text_part.startswith('<!DOCTYPE') or text_part.startswith('<html') or \
       header.startswith(b'<APM_DO_NOT_TOUCH'):
        return 'pdf_html'

    if text_part.startswith('AUTHOR=') or text_part.startswith('TI=') or \
       text_part.startswith('TITLE='):
        return 'metadata_text'

    if path.lower().endswith('.txt'):
        return 'plain_text'

    return 'unsupported'


# ── Extraction: Real PDF ─────────────────────────────────────────────────────

def extract_real_pdf(path: str) -> dict:
    """Extract full text from a genuine PDF using pdftotext, fallback to fitz."""
    result = {'full_text': '', 'extraction_method': None, 'extraction_error': None}

    # Primary: pdftotext
    try:
        proc = subprocess.run(
            ['pdftotext', '-enc', 'UTF-8', path, '-'],
            capture_output=True, timeout=60
        )
        if proc.returncode == 0:
            text = proc.stdout.decode('utf-8', errors='replace')
            if len(text.strip()) > 50:
                result['full_text'] = text
                result['extraction_method'] = 'pdftotext'
                return result
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        result['extraction_error'] = f'pdftotext failed: {str(e)}'

    # Fallback: PyMuPDF (fitz)
    try:
        import fitz
        doc = fitz.open(path)
        pages = []
        for page in doc:
            pages.append(page.get_text())
        doc.close()
        text = '\n'.join(pages)
        if text.strip():
            result['full_text'] = text
            result['extraction_method'] = 'fitz'
            return result
    except ImportError:
        result['extraction_error'] = (result['extraction_error'] or '') + '; fitz not available'
    except Exception as e:
        result['extraction_error'] = (result['extraction_error'] or '') + f'; fitz failed: {str(e)}'

    if not result['full_text']:
        result['extraction_error'] = (result['extraction_error'] or 'No text extracted')
    return result


# ── Extraction: HTML-saved-as-PDF ────────────────────────────────────────────

def extract_html_pdf(path: str) -> dict:
    """Extract metadata and abstract from HTML page saved as PDF."""
    result = {
        'title': None, 'authors': [], 'year': None, 'venue': None,
        'doi': None, 'url': None, 'abstract': None, 'keywords': [],
        'full_text': None, 'extraction_method': 'html_meta',
        'extraction_error': None
    }

    try:
        from bs4 import BeautifulSoup
    except ImportError:
        result['extraction_error'] = 'beautifulsoup4 not installed, using fallback'
        # Fallback: basic regex extraction
        return _extract_html_fallback(path, result)

    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            html = f.read()
    except OSError as e:
        result['extraction_error'] = f'read error: {str(e)}'
        return result

    soup = BeautifulSoup(html, 'html.parser')

    # ── Method 1: IEEE xplGlobal.document.metadata (embedded JSON) ──
    # Look for: xplGlobal.document.metadata = {...}
    ieee_match = re.search(
        r'xplGlobal\.document\.metadata\s*=\s*(\{.+?\});',
        html, re.DOTALL
    )
    if ieee_match:
        try:
            meta = json.loads(ieee_match.group(1))
            if not result['title']:
                result['title'] = meta.get('title')
            if not result['doi']:
                result['doi'] = meta.get('doi')
            if not result['abstract']:
                result['abstract'] = meta.get('abstract')
            if not result['authors']:
                authors = meta.get('authors', [])
                if isinstance(authors, list):
                    result['authors'] = [
                        a.get('name', '') if isinstance(a, dict) else str(a)
                        for a in authors
                    ]
            if not result['year']:
                result['year'] = meta.get('publicationYear') or meta.get('publicationDate', '')[:4]
            if not result['venue']:
                result['venue'] = meta.get('publicationTitle')
            if not result['keywords']:
                kw = meta.get('keywords', [])
                if isinstance(kw, list):
                    result['keywords'] = [str(k) for k in kw if k]
        except json.JSONDecodeError:
            pass

    # ── Method 2: <meta name="citation_*"> tags ──
    for tag in soup.find_all('meta', attrs={'name': re.compile(r'^citation_', re.I)}):
        name = tag.get('name', '').lower()
        content = tag.get('content', '').strip()
        if not content:
            continue
        if name == 'citation_title' and not result['title']:
            result['title'] = content
        elif name == 'citation_author' and content not in result['authors']:
            result['authors'].append(content)
        elif name == 'citation_publication_date' and not result['year']:
            # Extract year from date string like "2025-01-15"
            ym = re.match(r'(\d{4})', content)
            if ym:
                result['year'] = int(ym.group(1))
        elif name == 'citation_date' and not result['year']:
            ym = re.match(r'(\d{4})', content)
            if ym:
                result['year'] = int(ym.group(1))
        elif name == 'citation_journal_title' and not result['venue']:
            result['venue'] = content
        elif name == 'citation_conference_title' and not result['venue']:
            result['venue'] = content
        elif name == 'citation_doi' and not result['doi']:
            result['doi'] = content
        elif name == 'citation_keywords' and content not in result['keywords']:
            result['keywords'].append(content)
        elif name == 'citation_pdf_url' and not result['url']:
            result['url'] = content

    # ── Method 3: <meta property="og:description"> (full abstract) ──
    if not result['abstract']:
        og_desc = soup.find('meta', attrs={'property': 'og:description'}) or \
                  soup.find('meta', attrs={'name': 'og:description'})
        if og_desc and og_desc.get('content'):
            result['abstract'] = og_desc['content'].strip()

    # ── Method 4: <meta name="Description"> (may be truncated) ──
    if not result['abstract']:
        desc = soup.find('meta', attrs={'name': 'Description'})
        if desc and desc.get('content'):
            result['abstract'] = desc['content'].strip()

    # ── Method 5: <title> tag ──
    if not result['title'] and soup.title:
        title_text = soup.title.string
        if title_text:
            # Clean IEEE suffix like " | IEEE Conference Publication | IEEE Xplore"
            result['title'] = re.sub(r'\s*\|.*$', '', title_text).strip()

    # ── Method 6: <link rel="canonical"> for URL ──
    if not result['url']:
        canon = soup.find('link', attrs={'rel': 'canonical'})
        if canon and canon.get('href'):
            result['url'] = canon['href'].strip()

    # ── Extract visible body text as fallback full_text ──
    body = soup.find('body')
    if body:
        visible = body.get_text(separator='\n', strip=True)
        # Remove JS/CSS noise
        lines = [l.strip() for l in visible.split('\n') if len(l.strip()) > 40]
        if lines:
            result['full_text'] = '\n'.join(lines[:200])  # limit

    return result


def _extract_html_fallback(path: str, result: dict) -> dict:
    """Fallback: basic regex-based extraction when BeautifulSoup unavailable."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            html = f.read()
    except OSError as e:
        result['extraction_error'] = f'read error: {str(e)}'
        return result

    # Title
    t = re.search(r'<title>(.*?)</title>', html, re.DOTALL)
    if t:
        result['title'] = re.sub(r'\s*\|.*$', '', t.group(1)).strip()

    # DOI
    d = re.search(r'citation_doi[^>]*content="([^"]+)"', html)
    if d:
        result['doi'] = d.group(1)

    # Abstract from og:description
    a = re.search(r'og:description[^>]*content="([^"]+)"', html)
    if a:
        result['abstract'] = a.group(1)

    # Authors from citation_author
    for m in re.finditer(r'citation_author[^>]*content="([^"]+)"', html):
        name = m.group(1).strip()
        if name and name not in result['authors']:
            result['authors'].append(name)

    # Year from citation_date
    y = re.search(r'citation_date[^>]*content="([^"]+)"', html)
    if y:
        ym = re.match(r'(\d{4})', y.group(1))
        if ym:
            result['year'] = int(ym.group(1))

    # Venue
    v = re.search(r'citation_journal_title[^>]*content="([^"]+)"', html)
    if not v:
        v = re.search(r'citation_conference_title[^>]*content="([^"]+)"', html)
    if v:
        result['venue'] = v.group(1)

    # URL
    u = re.search(r'<link rel="canonical"[^>]*href="([^"]+)"', html)
    if u:
        result['url'] = u.group(1)

    # Keywords
    k = re.search(r'citation_keywords[^>]*content="([^"]+)"', html)
    if k:
        result['keywords'] = [kw.strip() for kw in k.group(1).split(';') if kw.strip()]

    return result


# ── Extraction: Metadata Text ────────────────────────────────────────────────

def extract_metadata_text(path: str) -> dict:
    """Parse KEY=VALUE formatted metadata file (Frontiers, MDPI, etc.)."""
    result = {
        'title': None, 'authors': [], 'year': None, 'venue': None,
        'doi': None, 'url': None, 'abstract': None, 'keywords': [],
        'full_text': None, 'extraction_method': 'metadata_text',
        'extraction_error': None
    }

    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except OSError as e:
        result['extraction_error'] = f'read error: {str(e)}'
        return result

    result['full_text'] = content

    # Parse KEY=VALUE pairs
    field_map = {
        'AUTHOR': 'authors',
        'TI': 'title',
        'TITLE': 'title',
        'JOURNAL': 'venue',
        'J': 'venue',
        'YEAR': 'year',
        'PY': 'year',
        'DOI': 'doi',
        'URL': 'url',
        'AB': 'abstract',
        'ABSTRACT': 'abstract',
        'KW': 'keywords',
        'KEYWORDS': 'keywords',
    }

    for line in content.split('\n'):
        line = line.strip()
        if '=' not in line:
            continue
        key, _, value = line.partition('=')
        key = key.strip().upper()
        value = value.strip()

        if not value:
            continue

        target = field_map.get(key)
        if target == 'authors':
            # Multiple authors may be separated by ; or ,
            for a in re.split(r'[;,]+', value):
                a = a.strip()
                if a and a not in result['authors']:
                    result['authors'].append(a)
        elif target == 'title' and not result['title']:
            result['title'] = value
        elif target == 'venue' and not result['venue']:
            result['venue'] = value
        elif target == 'year' and not result['year']:
            ym = re.match(r'(\d{4})', value)
            if ym:
                result['year'] = int(ym.group(1))
        elif target == 'doi' and not result['doi']:
            result['doi'] = value
        elif target == 'url' and not result['url']:
            result['url'] = value
        elif target == 'abstract' and not result['abstract']:
            result['abstract'] = value
        elif target == 'keywords' and value:
            for kw in re.split(r'[;,]+', value):
                kw = kw.strip()
                if kw and kw not in result['keywords']:
                    result['keywords'].append(kw)

    return result


# ── Extraction: Plain Text ───────────────────────────────────────────────────

def extract_plain_text(path: str) -> dict:
    """Read plain text file directly."""
    result = {
        'title': None, 'authors': [], 'year': None, 'venue': None,
        'doi': None, 'url': None, 'abstract': None, 'keywords': [],
        'full_text': None, 'extraction_method': 'plain_text',
        'extraction_error': None
    }
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            result['full_text'] = f.read()
    except OSError as e:
        result['extraction_error'] = f'read error: {str(e)}'
    return result


# ── Completeness Calculation ─────────────────────────────────────────────────

def head_extract(text: str, paper: dict):
    """Extract metadata from the first ~30 lines of full text as fallback."""
    if not text:
        return
    lines = text.strip().split('\n')
    head = '\n'.join(lines[:30])

    # DOI
    if not paper.get('doi'):
        doi_match = re.search(r'10\.\d{4,}/[^\s,;]+', head)
        if doi_match:
            paper['doi'] = doi_match.group(0).rstrip('.')

    # Title: first non-empty line that looks like a title
    if not paper.get('title'):
        for line in lines[:5]:
            line = line.strip()
            if line and 10 < len(line) < 200 and not line.startswith(
                ('Received', 'Submitted', 'Abstract', 'DOI:', '©', 'arXiv:', 'VOLUME')
            ):
                if not re.match(r'^(Manuscript|IEEE|Journal|\d+\s+\d+)', line, re.I):
                    paper['title'] = line
                    break

    # Year
    if not paper.get('year'):
        year_match = re.search(r'(?:©|\(|=)\s*(\d{4})\)?', head)
        if year_match:
            paper['year'] = int(year_match.group(1))

    # Abstract section
    if not paper.get('abstract'):
        abs_match = re.search(
            r'(?:ABSTRACT|Abstract)\s*(.*?)(?:INDEX TERMS|Keywords|I(?:\.|NTRODUCTION)|1(?:\s|\.))',
            head, re.DOTALL
        )
        if abs_match:
            abstract = abs_match.group(1).strip()
            if len(abstract) > 50:
                paper['abstract'] = abstract[:2000]


def calc_completeness(paper: dict) -> dict:
    """Calculate which fields have meaningful content."""
    return {
        'has_title': bool(paper.get('title')),
        'has_authors': len(paper.get('authors', [])) > 0,
        'has_abstract': bool(paper.get('abstract')),
        'has_doi': bool(paper.get('doi')),
        'has_full_text': bool(paper.get('full_text')) and len(paper['full_text'].strip()) > 200,
    }


# ── Pipeline ─────────────────────────────────────────────────────────────────

def process_file(file_path: str) -> dict:
    """Process a single file: classify, extract, return paper dict."""
    path = Path(file_path)
    classification = classify_file(str(path))
    size_kb = round(path.stat().st_size / 1024, 1)

    paper = {
        'file_path': str(path.resolve()),
        'filename': path.name,
        'classification': classification,
        'size_kb': size_kb,
        'title': None, 'authors': [], 'year': None, 'venue': None,
        'doi': None, 'url': None, 'abstract': None, 'keywords': [],
        'full_text': None,
        'completeness': {},
        'extraction_method': None,
        'extraction_error': None
    }

    if classification in ('pdf_real', 'plain_text'):
        extracted = extract_real_pdf(str(path)) if classification == 'pdf_real' else extract_plain_text(str(path))
        paper.update(extracted)
        # Try to extract metadata from text head (for PDFs without embedded metadata)
        head_extract(paper.get('full_text', ''), paper)
    elif classification == 'pdf_html':
        extracted = extract_html_pdf(str(path))
        paper.update(extracted)
    elif classification == 'metadata_text':
        extracted = extract_metadata_text(str(path))
        paper.update(extracted)
    else:
        paper['extraction_error'] = 'unsupported file format'
        paper['completeness'] = calc_completeness(paper)
        return paper

    paper['completeness'] = calc_completeness(paper)
    return paper


def process_folder(folder_path: str) -> list:
    """Scan folder recursively and process all paper files."""
    folder = Path(folder_path)
    if not folder.is_dir():
        print(json.dumps({'error': f'Folder not found: {folder_path}'}))
        sys.exit(1)

    # Collect files: pdf, txt, html (deduplicated on case-insensitive systems)
    seen = set()
    files = []
    for ext in ['*.pdf', '*.txt', '*.html', '*.htm']:
        for f in folder.rglob(ext):
            # Dedup on Windows where glob is case-insensitive
            key = str(f.resolve()).lower()
            if key not in seen:
                seen.add(key)
                files.append(f)

    # Filter out common non-paper files
    skip_patterns = re.compile(
        r'(papers_list|uninstall_keys|\.gitkeep|README|extract_papers|test_extract)', re.I
    )
    files = [f for f in files if not skip_patterns.search(f.name)]

    if not files:
        print(json.dumps({'error': f'No paper files found in {folder_path}'}))
        sys.exit(1)

    results = []
    errors = []
    for f in sorted(files):
        try:
            paper = process_file(str(f))
            results.append(paper)
        except Exception as e:
            errors.append({'file': str(f), 'error': str(e), 'traceback': traceback.format_exc()})

    output = {'papers': results, 'total': len(results)}
    if errors:
        output['errors'] = errors
    return output


# ── Main ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    # Ensure UTF-8 output regardless of system locale
    if sys.stdout.encoding != 'utf-8':
        sys.stdout = open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1)

    if len(sys.argv) < 2:
        print(json.dumps({'error': 'Usage: python extract_papers.py <folder_path>'}))
        sys.exit(1)

    folder = sys.argv[1]
    result = process_folder(folder)
    print(json.dumps(result, ensure_ascii=False, indent=2))
