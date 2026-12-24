"""
Markdown-to-HTML Documentation Engine for AetherSpace.

Supports two strictly separated sources:
1. Public User Documentation (`docs_public/*.md`) -> served at `/docs/`
2. Internal Engineering Documentation (`docs/**/*.md`) -> served at `/internal-docs/` (gated by per-user permission)

Every `.md` edit on disk is automatically reflected in the rendered HTML output
with Bleach XSS sanitization, rewritten `.md` cross-links, heading anchor IDs, and extracted Table of Contents.
"""
from dataclasses import dataclass, field
from datetime import datetime
import html
import math
import os
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote

import bleach
from bs4 import BeautifulSoup
import markdown
from django.conf import settings
from django.urls import reverse
from django.utils.safestring import mark_safe


PUBLIC_DOCS_DIR = Path(settings.BASE_DIR) / 'docs_public'
INTERNAL_DOCS_DIR = Path(settings.BASE_DIR) / 'docs'

DOCS_ALLOWED_TAGS = [
    'p', 'strong', 'b', 'em', 'i', 'u', 's', 'strike', 'del', 'code', 'pre',
    'blockquote', 'ul', 'ol', 'li', 'a', 'br', 'span', 'input', 'div',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td', 'img',
    'details', 'summary',
]

DOCS_ALLOWED_ATTRIBUTES = {
    'a': ['href', 'title', 'target', 'rel', 'class', 'id'],
    'span': ['class', 'id'],
    'input': ['type', 'checked', 'disabled', 'class'],
    'li': ['class', 'id'],
    'ul': ['class'],
    'ol': ['class'],
    'div': ['class', 'id'],
    'blockquote': ['class'],
    'h1': ['class', 'id'],
    'h2': ['class', 'id'],
    'h3': ['class', 'id'],
    'h4': ['class', 'id'],
    'h5': ['class', 'id'],
    'h6': ['class', 'id'],
    'p': ['class'],
    'hr': ['class'],
    'del': ['class'],
    'th': ['align', 'class'],
    'td': ['align', 'class'],
    'table': ['class'],
    'code': ['class'],
    'pre': ['class'],
    'img': ['src', 'alt', 'title', 'class', 'width', 'height'],
    'details': ['class', 'open'],
    'summary': ['class'],
}

DOCS_ALLOWED_PROTOCOLS = ['http', 'https', 'mailto']

_FRONTMATTER_RE = re.compile(r'^\s*---\s*\r?\n(.*?)\r?\n---\s*\r?\n', re.DOTALL)
_ORDER_PREFIX_RE = re.compile(r'^(\d+)[-_](.+)$')
_PUBLIC_CATEGORY_RANK = {
    'Foundations': 0,
    'Engineering Execution': 1,
    'Collaboration & Storage': 2,
    'Preferences & Administration': 3,
    'Reference & Governance': 4,
    'Guides': 5,
}
_INTERNAL_META_GROUP_LABELS = {
    '': 'Architecture & Operations',
    '05_MODULES': 'Module Specifications',
    'guides': 'Service Integration Guides',
    'decisions': 'Architecture Decisions & Governance',
    'diagrams': 'Architecture Diagrams',
    'proposals': 'Implemented Proposals & Remediation Records',
    'archive': 'Archived Blueprint Drafts (05-09-2026)',
}
_EXCLUDED_INTERNAL_DIRS = {'CHAT_TRANSFER', 'archive'}
_EXCLUDED_INTERNAL_FILES = {
    '15_DOCUMENTATION_AUDIT.md',
    '16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md',
}
_LEGACY_SEPTEMBER_FILES = {
    '00_PROJECT_BLUEPRINT.md',
    '02_ARCHITECTURE.md',
    '04_SECURITY_RBAC.md',
    '05_FREE_TIER_ARCHITECTURE.md',
    '06_MODULE_IMPLEMENTATION_PLAN.md',
    '07_ADMIN_PANEL_SPEC.md',
    '09_TESTING_CHECKLIST.md',
    '10_AGENT_WORKFLOW.md',
    '11_PAGE_ACCEPTANCE_CRITERIA.md',
    '12_FUTURE_OPTIONAL_FEATURES.md',
}

PUBLIC_DOC_SLUG_ALIASES = {
    'tasks-sprints-and-reviews': 'tasks-sprints-and-backlog',
    'bug-tracking': 'bug-management',
    'chat-calendar-and-files': 'team-chat-and-dms',
    'meet-hub': 'meet-hub-and-calling',
    'shortcuts-and-faq': 'shortcuts-and-faqs',
}

INTERNAL_DOC_PATH_ALIASES = {
    '15_DOCUMENTATION_AUDIT.md': '00_DOCUMENTATION_INDEX.md',
    '16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md': '00_DOCUMENTATION_INDEX.md',
}


@dataclass
class DocPage:
    slug: str
    rel_path: str
    title: str
    category: str
    description: str
    order: int
    icon: str
    updated_at: datetime
    reading_minutes: int
    raw_markdown: str
    search_text: str
    html_content: str = ''
    toc: list = field(default_factory=list)
    is_legacy: bool = False
    last_reviewed: str = ''


def _parse_frontmatter(raw_text: str):
    """Extract simple key: value YAML frontmatter if present."""
    match = _FRONTMATTER_RE.match(raw_text)
    if not match:
        return {}, raw_text

    meta = {}
    for line in match.group(1).splitlines():
        if ':' not in line:
            continue
        key, val = line.split(':', 1)
        key = key.strip().lower()
        val = val.strip().strip('"').strip("'")
        if key:
            meta[key] = val

    body = raw_text[match.end():]
    return meta, body


def _extract_first_h1_heading(body: str) -> str:
    """Extract the first top-level Markdown H1 heading in linear O(N) time."""
    for line in (body or '').splitlines():
        stripped = line.lstrip()
        if stripped.startswith('#'):
            rest = stripped[1:]
            if rest and rest[0].isspace():
                heading = rest.strip()
                if heading:
                    return heading
    return ''


def _strip_markdown_links_and_images(text: str) -> str:
    """Strip Markdown images and unwrap [label](url) links in linear O(N) time."""
    if not text or '[' not in text:
        return text

    out = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] == '!' and i + 1 < n and text[i + 1] == '[':
            close_br = text.find(']', i + 2)
            if close_br != -1 and close_br + 1 < n and text[close_br + 1] == '(':
                close_par = text.find(')', close_br + 2)
                if close_par != -1 and close_par > close_br + 2:
                    out.append(' ')
                    i = close_par + 1
                    continue
        if text[i] == '[':
            close_br = text.find(']', i + 1)
            next_open = text.find('[', i + 1)
            if next_open != -1 and (close_br == -1 or next_open < close_br):
                out.append(text[i:next_open])
                i = next_open
                continue
            if close_br != -1 and close_br + 1 < n and text[close_br + 1] == '(':
                close_par = text.find(')', close_br + 2)
                if close_par != -1 and close_par > close_br + 2:
                    out.append(text[i + 1:close_br])
                    i = close_par + 1
                    continue
        out.append(text[i])
        i += 1
    return ''.join(out)


def _strip_markdown_noise(text: str) -> str:
    """Create clean plain text for search snippets and reading-time estimates."""
    cleaned = re.sub(r'```[\s\S]*?```', ' ', text)
    cleaned = re.sub(r'`([^`]*)`', r'\1', cleaned)
    cleaned = _strip_markdown_links_and_images(cleaned)
    cleaned = re.sub(r'(?m)^\s*(?:[-*_]{3,}|#{1,6}|[-*+>]+)\s*', ' ', cleaned)
    cleaned = re.sub(r'[#*~|`]+', ' ', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned)
    return cleaned.strip()


def _infer_summary(body: str) -> str:
    """Infer a concise 1-sentence summary from the first non-heading paragraph."""
    for block in re.split(r'\r?\n\s*\r?\n', body.strip()):
        block = block.strip()
        if not block or block.startswith('#') or block.startswith('```') or block.startswith('|'):
            continue
        plain = _strip_markdown_noise(block)
        if plain:
            return plain[:177] + '...' if len(plain) > 180 else plain
    return ''


def _flatten_toc(tokens) -> list:
    """Flatten markdown toc_tokens into sidebar-friendly items (h2 and h3)."""
    items = []

    def _walk(nodes):
        for node in nodes:
            level = node.get('level', 2)
            if 2 <= level <= 3:
                items.append({
                    'level': level,
                    'id': node.get('id', ''),
                    'name': html.unescape(node.get('name', '')),
                })
            if node.get('children'):
                _walk(node['children'])

    _walk(tokens or [])
    return items


def _rewrite_markdown_links(raw_html: str, is_internal: bool = False, current_rel_path: str = '') -> str:
    """
    Rewrite `file:///.../docs/*.md` and relative `*.md` links inside converted Markdown
    so clicking cross-document links navigates cleanly to the rendered HTML doc routes.
    """
    if '<a ' not in raw_html and '<a>' not in raw_html:
        return raw_html

    soup = BeautifulSoup(raw_html, 'html.parser')
    current_dir = posixpath.dirname(current_rel_path or '')

    public_slug_by_rel = {}
    if not is_internal and PUBLIC_DOCS_DIR.exists():
        for pub_path in PUBLIC_DOCS_DIR.glob('*.md'):
            if pub_path.is_file():
                meta, _ = _parse_frontmatter(pub_path.read_text(encoding='utf-8', errors='replace'))
                stem = pub_path.stem
                m = _ORDER_PREFIX_RE.match(stem)
                default_slug = m.group(2) if m else stem.lower().replace('_', '-')
                public_slug_by_rel[pub_path.name] = meta.get('slug') or default_slug

    internal_paths_by_rel = _get_internal_doc_path_map() if is_internal else {}

    for anchor in soup.find_all('a'):
        href = (anchor.get('href') or '').strip()
        if not href or href.startswith(('#', 'http://', 'https://', 'mailto:', '/')):
            continue

        path_part, _, fragment = href.partition('#')
        frag_suffix = f'#{fragment}' if fragment else ''
        decoded_path = unquote(path_part).replace('\\', '/')

        # 1. Handle local file:/// links pointing to docs/*.md or docs_public/*.md
        if decoded_path.lower().startswith('file://'):
            docs_match = re.search(r'/docs/(.+\.md)$', decoded_path, re.IGNORECASE)
            if docs_match and is_internal:
                rel_md = posixpath.normpath(docs_match.group(1)).lstrip('./')
                if rel_md in internal_paths_by_rel:
                    anchor['href'] = reverse('core:internal_docs_detail', kwargs={'doc_path': rel_md}) + frag_suffix
                    continue

            public_match = re.search(r'/docs_public/([^/]+\.md)$', decoded_path, re.IGNORECASE)
            if public_match:
                pub_name = public_match.group(1)
                if pub_name in public_slug_by_rel:
                    anchor['href'] = reverse('core:docs_detail', kwargs={'slug': public_slug_by_rel[pub_name]}) + frag_suffix
                    continue

            # Unlink unsupported file:// links cleanly instead of leaving a dead underlined fake link
            anchor.unwrap()
            continue

            # 2. Handle relative .md links inside docs/ or docs_public/
        if decoded_path.lower().endswith('.md'):
            candidates = []
            joined = posixpath.normpath(posixpath.join(current_dir, decoded_path)) if current_dir else posixpath.normpath(decoded_path)
            candidates.append(joined.lstrip('./'))
            candidates.append(posixpath.normpath(decoded_path).lstrip('./'))
            if decoded_path.startswith('docs/'):
                candidates.append(posixpath.normpath(decoded_path[len('docs/'):]).lstrip('./'))

            resolved_href = None
            if is_internal:
                for cand_rel in candidates:
                    if cand_rel.startswith('..'):
                        continue
                    cand_rel = INTERNAL_DOC_PATH_ALIASES.get(cand_rel, cand_rel)
                    if cand_rel in internal_paths_by_rel:
                        resolved_href = reverse('core:internal_docs_detail', kwargs={'doc_path': cand_rel}) + frag_suffix
                        break
            else:
                for cand_rel in candidates:
                    base_name = posixpath.basename(cand_rel)
                    if base_name in public_slug_by_rel:
                        resolved_href = reverse('core:docs_detail', kwargs={'slug': public_slug_by_rel[base_name]}) + frag_suffix
                        break
                    stem_name = posixpath.splitext(base_name)[0]
                    alias_match = _ORDER_PREFIX_RE.match(stem_name)
                    alias_slug = alias_match.group(2) if alias_match else stem_name.lower().replace('_', '-')
                    canonical_slug = PUBLIC_DOC_SLUG_ALIASES.get(alias_slug)
                    if canonical_slug:
                        resolved_href = reverse('core:docs_detail', kwargs={'slug': canonical_slug}) + frag_suffix
                        break

            if resolved_href:
                anchor['href'] = resolved_href
                continue
            anchor.unwrap()
            continue

    return str(soup)


def _normalize_markdown_lists(markdown_body: str) -> str:
    """
    Ensure lists immediately following a paragraph line (without a blank line)
    render as proper HTML <ul>/<ol> lists in Python-Markdown outside fenced code blocks.
    """
    lines = (markdown_body or '').splitlines()
    out = []
    in_fence = False
    list_re = re.compile(r'^\s*(?:[-*+]\s+|\d+\.\s+)')
    non_para_re = re.compile(r'^\s*(?:$|#{1,6}\s|[-*+]\s+|\d+\.\s+|>\s|\||```|~~~|---|===)')

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('```') or stripped.startswith('~~~'):
            in_fence = not in_fence
            out.append(line)
            continue

        if not in_fence and list_re.match(line) and out:
            prev = out[-1]
            if not non_para_re.match(prev):
                out.append('')

        out.append(line)

    return '\n'.join(out)


def _inject_details_markdown_attr(md_text: str) -> str:
    """Ensure <details> tags include markdown=\"1\" using linear O(N) scanning."""
    if not md_text or '<details' not in md_text.lower():
        return md_text

    lower_text = md_text.lower()
    out = []
    n = len(md_text)
    i = 0
    while i < n:
        idx = lower_text.find('<details', i)
        if idx == -1:
            out.append(md_text[i:])
            break
        out.append(md_text[i:idx])
        after = idx + 8
        if after < n and not (lower_text[after].isspace() or lower_text[after] == '>'):
            out.append(md_text[idx:after])
            i = after
            continue
        close_gt = md_text.find('>', after)
        if close_gt == -1:
            out.append(md_text[idx:])
            break
        attrs = md_text[after:close_gt]
        if not re.search(r'\bmarkdown\s*=', attrs, flags=re.IGNORECASE):
            out.append(f'<details{attrs} markdown="1">')
        else:
            out.append(md_text[idx:close_gt + 1])
        i = close_gt + 1
    return ''.join(out)


def render_markdown_document(
    markdown_body: str,
    preserve_mermaid: bool = True,
    current_rel_path: str = '',
    is_internal: bool = None,
):
    """
    Convert Markdown into sanitized HTML and return (mark_safe(html), flat_toc).
    Heading anchor IDs are preserved for interactive Table of Contents navigation,
    and local/relative `.md` cross-links resolve strictly within public or internal boundaries.
    """
    if is_internal is None:
        is_internal = bool(preserve_mermaid)

    md = markdown.Markdown(
        extensions=[
            'extra',
            'fenced_code',
            'tables',
            'sane_lists',
            'toc',
        ],
        extension_configs={
            'toc': {
                'permalink': False,
                'toc_depth': '2-3',
            }
        },
    )
    normalized_md = _normalize_markdown_lists(markdown_body or '')
    # Enable md_in_html inside collapsible <details> panels so lists/bold/code render cleanly.
    normalized_md = _inject_details_markdown_attr(normalized_md)
    raw_html = md.convert(normalized_md)
    rewritten_html = _rewrite_markdown_links(
        raw_html,
        is_internal=is_internal,
        current_rel_path=current_rel_path,
    )
    cleaned_html = bleach.clean(
        rewritten_html,
        tags=DOCS_ALLOWED_TAGS,
        attributes=DOCS_ALLOWED_ATTRIBUTES,
        protocols=DOCS_ALLOWED_PROTOCOLS,
        strip=True,
    )
    if preserve_mermaid:
        def _replace_mermaid_block(match):
            source_raw = html.unescape(match.group(1)).strip()
            # Mermaid v10/v11 strict flowcharts reject <br/>, <-->|label|, -.x|label|, and unquoted parens/slashes in |label|.
            source_safe = re.sub(r'<br\s*/?>', ' - ', source_raw, flags=re.IGNORECASE)
            source_safe = re.sub(r'<-->\|([^|\n]+)\|', r'-->|\1|', source_safe)
            source_safe = re.sub(r'-\.x\|([^|\n]+)\|', r'-.->|\1|', source_safe)
            source_safe = re.sub(
                r'\|([^"\n|][^|\n]*[()/&<>:][^|\n]*)\|',
                lambda m: '|"' + m.group(1).strip() + '"|',
                source_safe,
            )
            escaped_source = html.escape(source_safe)
            return (
                '<div class="mermaid-card my-6 rounded-2xl border border-slate-200 dark:border-zinc-700/80 '
                'bg-slate-50 dark:bg-[#0f172a] overflow-hidden shadow-sm">'
                '<div class="mermaid-toolbar flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 '
                'border-b border-slate-200 dark:border-zinc-700/80 bg-white/80 dark:bg-[#090f1d] text-xs">'
                '<div class="flex items-center space-x-2">'
                '<span class="w-2 h-2 rounded-full bg-sky-500"></span>'
                '<span class="font-bold text-slate-700 dark:text-zinc-200">Architecture &amp; Flow Diagram</span>'
                '</div>'
                '<div class="flex items-center space-x-1.5">'
                '<button type="button" data-mermaid-zoom="out" class="px-2 py-1 rounded-lg border border-slate-200 dark:border-zinc-700 text-slate-600 dark:text-zinc-300 hover:bg-slate-100 dark:hover:bg-zinc-800 font-mono" title="Zoom Out">&minus;</button>'
                '<span data-mermaid-scale class="px-1.5 font-mono text-[11px] text-slate-500 dark:text-zinc-400">100%</span>'
                '<button type="button" data-mermaid-zoom="in" class="px-2 py-1 rounded-lg border border-slate-200 dark:border-zinc-700 text-slate-600 dark:text-zinc-300 hover:bg-slate-100 dark:hover:bg-zinc-800 font-mono" title="Zoom In">+</button>'
                '<button type="button" data-mermaid-zoom="reset" class="px-2 py-1 rounded-lg border border-slate-200 dark:border-zinc-700 text-slate-600 dark:text-zinc-300 hover:bg-slate-100 dark:hover:bg-zinc-800 text-[11px] font-semibold">Reset</button>'
                '<button type="button" data-mermaid-expand class="px-2.5 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-bold transition-colors">Expand</button>'
                '</div>'
                '</div>'
                '<div class="mermaid-viewport overflow-auto p-5 sm:p-6 min-h-[220px] flex items-start justify-start">'
                '<div class="mermaid-stage origin-top-left transition-transform duration-150"></div>'
                '</div>'
                f'<pre class="mermaid-source hidden" style="display:none" aria-hidden="true">{escaped_source}</pre>'
                '</div>'
            )

        cleaned_html = re.sub(
            r'<pre>\s*<code\b(?=[^>]*\bclass=["\'][^"\']*\blanguage-mermaid\b[^"\']*["\'])[^>]*>([\s\S]*?)</code>\s*</pre>',
            _replace_mermaid_block,
            cleaned_html,
            flags=re.IGNORECASE,
        )

    toc = _flatten_toc(getattr(md, 'toc_tokens', []))
    return mark_safe(cleaned_html), toc


def _build_doc_page(
    file_path: Path,
    root_dir: Path,
    is_internal: bool = False,
    render_html: bool = False,
) -> DocPage:
    raw_text = file_path.read_text(encoding='utf-8', errors='replace')
    if file_path.suffix.lower() == '.mmd':
        meta = {}
        pretty_name = file_path.stem.replace('-', ' ').replace('_', ' ').title()
        body = f"# {pretty_name}\n\n```mermaid\n{raw_text.strip()}\n```\n"
    else:
        meta, body = _parse_frontmatter(raw_text)

    rel_path = file_path.relative_to(root_dir).as_posix()
    stem = file_path.stem
    order_match = _ORDER_PREFIX_RE.match(stem)

    default_order = int(order_match.group(1)) if order_match else 999
    default_slug = order_match.group(2) if order_match else stem.lower().replace('_', '-')

    heading_text = _extract_first_h1_heading(body)
    inferred_title = heading_text if heading_text else stem.replace('-', ' ').replace('_', ' ').title()
    inferred_title = _strip_markdown_noise(inferred_title)

    parent_rel = file_path.parent.relative_to(root_dir).as_posix()
    if parent_rel == '.':
        parent_rel = ''

    is_legacy = is_internal and (
        parent_rel == 'archive'
        or (parent_rel == '' and file_path.name in _LEGACY_SEPTEMBER_FILES)
    )
    if is_internal:
        if is_legacy and parent_rel == '':
            default_category = 'Archived Blueprint Drafts (05-09-2026)'
        else:
            default_category = _INTERNAL_META_GROUP_LABELS.get(parent_rel, parent_rel.replace('_', ' ').title())
    else:
        default_category = 'Guides'

    title = meta.get('title') or inferred_title
    slug = meta.get('slug') or default_slug
    category = meta.get('category') or default_category
    description = meta.get('description') or _infer_summary(body)
    last_reviewed = meta.get('last_reviewed') or ''
    try:
        order = int(meta.get('order', default_order))
    except (TypeError, ValueError):
        order = default_order
    icon = meta.get('icon') or ('file' if is_internal else 'book')

    plain_text = _strip_markdown_noise(body)
    word_count = max(len(plain_text.split()), 1)
    reading_minutes = max(1, math.ceil(word_count / 200))
    updated_at = datetime.fromtimestamp(file_path.stat().st_mtime)

    html_content = ''
    toc = []
    if render_html:
        html_content, toc = render_markdown_document(
            body,
            preserve_mermaid=True,
            is_internal=is_internal,
            current_rel_path=rel_path,
        )

    return DocPage(
        slug=rel_path if is_internal else slug,
        rel_path=rel_path,
        title=title,
        category=category,
        description=description,
        order=order,
        icon=icon,
        updated_at=updated_at,
        reading_minutes=reading_minutes,
        raw_markdown=body,
        search_text=f"{title} {slug} {category} {description} {plain_text}".lower(),
        html_content=html_content,
        toc=toc,
        is_legacy=is_legacy,
        last_reviewed=last_reviewed,
    )


def _is_safe_subpath(root_dir: Path, candidate: Path) -> bool:
    try:
        root_resolved = os.path.realpath(str(root_dir))
        candidate_resolved = os.path.realpath(str(candidate))
        return os.path.commonpath([root_resolved, candidate_resolved]) == root_resolved
    except ValueError:
        return False


def get_public_docs(query: str = '') -> list:
    """Return ordered list of public DocPage summaries from `docs_public/*.md`."""
    if not PUBLIC_DOCS_DIR.exists():
        return []

    docs = []
    for file_path in sorted(PUBLIC_DOCS_DIR.glob('*.md')):
        if not file_path.is_file() or not _is_safe_subpath(PUBLIC_DOCS_DIR, file_path):
            continue
        if file_path.name.startswith('.'):
            continue
        doc = _build_doc_page(file_path, PUBLIC_DOCS_DIR, is_internal=False, render_html=False)
        docs.append(doc)

    docs.sort(key=lambda d: (_PUBLIC_CATEGORY_RANK.get(d.category, 99), d.order, d.rel_path))
    if query:
        q_lower = query.strip().lower()
        docs = [d for d in docs if q_lower in d.search_text]
    return docs


def get_public_doc_by_slug(slug: str):
    """
    Resolve and render a single public Markdown guide by its slug.
    Returns (doc_page, prev_doc, next_doc, all_docs) or (None, None, None, all_docs).
    """
    if not slug or '/' in slug or '\\' in slug or '..' in slug:
        return None, None, None, get_public_docs()

    all_docs = get_public_docs()
    for idx, summary_doc in enumerate(all_docs):
        if summary_doc.slug == slug:
            file_path = PUBLIC_DOCS_DIR / summary_doc.rel_path
            if not file_path.is_file() or not _is_safe_subpath(PUBLIC_DOCS_DIR, file_path):
                break
            rendered_doc = _build_doc_page(file_path, PUBLIC_DOCS_DIR, is_internal=False, render_html=True)
            prev_doc = all_docs[idx - 1] if idx > 0 else None
            next_doc = all_docs[idx + 1] if idx + 1 < len(all_docs) else None
            return rendered_doc, prev_doc, next_doc, all_docs

    return None, None, None, all_docs


def _get_internal_doc_path_map() -> dict:
    """
    Enumerate strictly allowed internal engineering files (`docs/**/*.md` and `docs/diagrams/*.mmd`)
    directly from the trusted documentation directory without joining user-supplied paths.
    """
    if not INTERNAL_DOCS_DIR.exists():
        return {}

    path_map = {}
    candidate_files = sorted(
        list(INTERNAL_DOCS_DIR.rglob('*.md')) + list((INTERNAL_DOCS_DIR / 'diagrams').glob('*.mmd'))
    )
    for file_path in candidate_files:
        if not file_path.is_file() or not _is_safe_subpath(INTERNAL_DOCS_DIR, file_path):
            continue
        rel_path = file_path.relative_to(INTERNAL_DOCS_DIR).as_posix()
        rel_parts = Path(rel_path).parts
        if (
            any(part.startswith('.') or part in _EXCLUDED_INTERNAL_DIRS for part in rel_parts)
            or file_path.name in _EXCLUDED_INTERNAL_FILES
        ):
            continue
        path_map[rel_path] = file_path
    return path_map


def get_internal_docs(query: str = '') -> list:
    """Return all internal engineering docs (`docs/**/*.md` and `docs/diagrams/*.mmd`)."""
    docs = [
        _build_doc_page(file_path, INTERNAL_DOCS_DIR, is_internal=True, render_html=False)
        for file_path in _get_internal_doc_path_map().values()
    ]

    def _sort_key(doc: DocPage):
        group_rank = {
            'Architecture & Operations': 0,
            'Module Specifications': 1,
            'Service Integration Guides': 2,
            'Architecture Decisions & Governance': 3,
            'Architecture Diagrams': 4,
            'Implemented Proposals & Remediation Records': 5,
            'Archived Blueprint Drafts (05-09-2026)': 6,
        }.get(doc.category, 7)
        return (group_rank, doc.order, doc.rel_path)

    docs.sort(key=_sort_key)
    if query:
        q_lower = query.strip().lower()
        docs = [d for d in docs if q_lower in d.search_text or q_lower in d.rel_path.lower()]
    return docs


def get_internal_doc_by_path(rel_path: str):
    """
    Resolve and render a single internal document (`docs/**/*.md` or `docs/diagrams/*.mmd`) safely.
    Resolves strictly against pre-enumerated repository paths from `docs/`.
    """
    if not rel_path or '\\' in rel_path or '..' in rel_path:
        return None
    normalized = rel_path.lstrip('/')
    trusted_file = _get_internal_doc_path_map().get(normalized)
    if trusted_file is None:
        return None

    return _build_doc_page(trusted_file, INTERNAL_DOCS_DIR, is_internal=True, render_html=True)
