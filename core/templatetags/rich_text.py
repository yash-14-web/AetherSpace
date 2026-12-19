import re
import bleach
import markdown
from django import template
from django.utils.safestring import mark_safe

register = template.Library()

ALLOWED_TAGS = [
    'p', 'strong', 'b', 'em', 'i', 'u', 's', 'strike', 'del', 'code', 'pre',
    'blockquote', 'ul', 'ol', 'li', 'a', 'br', 'span', 'input', 'div',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td'
]

ALLOWED_ATTRIBUTES = {
    'a': ['href', 'title', 'target', 'rel', 'class'],
    'span': ['class', 'data-contributor-id', 'data-user-id', 'data-user-hover', 'data-user-name', 'data-workspace-slug'],
    'input': ['type', 'checked', 'disabled', 'class'],
    'li': ['class'],
    'ul': ['class'],
    'ol': ['class'],
    'div': ['class'],
    'blockquote': ['class'],
    'h1': ['class'],
    'h2': ['class'],
    'h3': ['class'],
    'h4': ['class'],
    'h5': ['class'],
    'h6': ['class'],
    'p': ['class'],
    'hr': ['class'],
    'del': ['class'],
    'th': ['align', 'class'],
    'td': ['align', 'class'],
    'table': ['class'],
    'code': ['class'],
    'pre': ['class'],
}

ALLOWED_PROTOCOLS = ['http', 'https', 'mailto']


# Bounded, linear MENTION_PATTERN (ReDoS hardened: strict token length bounds and bounded whitespace)
MENTION_PATTERN = re.compile(
    r'(?<![a-zA-Z0-9_])(?:'
    r'@\[([^\]\r\n]{1,100})\]\(([a-zA-Z0-9_-]{1,64})\)|'
    r'@(\d{5}[A-Za-z])\b|'
    r'@([A-Z][a-zA-Z0-9_]{0,40}(?:\s[A-Z][a-zA-Z0-9_]{0,40}){1,4}|[a-zA-Z0-9_.-]{1,40})\b'
    r')'
)


def extract_mention_cids(content):
    """
    Deterministically extract Contributor IDs from text mentions with zero regex backtracking.
    Recognizes:
    - Format 1: @[Display Name](CID) e.g. @[Ramu M](26457C)
    - Format 2: @CID e.g. @26457C
    Where Contributor ID is 5 digits followed by 1 ASCII letter (e.g. 26457C).
    Guarantees strict linear O(N) execution regardless of malicious repetition or malformed formatting.
    """
    if not content or '@' not in content:
        return set()

    cids = set()
    n = len(content)
    i = 0

    while i < n:
        at_pos = content.find('@', i)
        if at_pos == -1:
            break

        # Check for Format 1: @[Display Name](CID)
        if at_pos + 1 < n and content[at_pos + 1] == '[':
            max_bracket = min(at_pos + 102, n)
            bracket_end = content.find(']', at_pos + 2, max_bracket)
            newline_pos = content.find('\n', at_pos + 2, bracket_end if bracket_end != -1 else max_bracket)
            if newline_pos != -1:
                bracket_end = -1

            if bracket_end != -1 and bracket_end + 1 < n and content[bracket_end + 1] == '(':
                max_paren = min(bracket_end + 18, n)
                paren_end = content.find(')', bracket_end + 2, max_paren)
                if paren_end != -1:
                    candidate = content[bracket_end + 2:paren_end].strip()
                    if len(candidate) == 6 and candidate[:5].isdigit() and candidate[5].isalpha():
                        cids.add(candidate)
                        i = paren_end + 1
                        continue

        # Check for Format 2: @CID (5 digits + 1 letter)
        cid_candidate = content[at_pos + 1:at_pos + 7]
        if len(cid_candidate) == 6 and cid_candidate[:5].isdigit() and cid_candidate[5].isalpha():
            prev_ok = (at_pos == 0) or (not content[at_pos - 1].isalnum() and content[at_pos - 1] != '_')
            next_ok = (at_pos + 7 >= n) or (not content[at_pos + 7].isalnum() and content[at_pos + 7] != '_')
            if prev_ok and next_ok:
                cids.add(cid_candidate)
                i = at_pos + 7
                continue

        i = at_pos + 1

    return cids


def _mention_replacer(match):
    # 1. Complex mentions: @[Full Name](ID)
    if match.group(1) and match.group(2):
        name = match.group(1)
        user_id = match.group(2)
        return (
            f'<span class="aether-mention select-none" data-user-hover="" data-user-id="{user_id}" '
            f'data-user-name="{name}">@{name}</span>'
        )

    # 2. Simple mentions by Contributor ID: @76044C
    if match.group(3):
        cid = match.group(3)
        return (
            f'<span class="aether-mention font-mono font-bold select-none" data-user-hover="" data-contributor-id="{cid}" '
            f'data-user-name="{cid}">@{cid}</span>'
        )

    # 3. Text mentions by name or username: @Lead Developer or @username
    if match.group(4):
        raw_name = match.group(4).strip()
        return (
            f'<span class="aether-mention select-none" data-user-hover="" data-user-name="{raw_name}">@{raw_name}</span>'
        )

    return match.group(0)


def transform_mentions(text):
    """
    Transforms @[Full Name](CONTRIBUTOR_ID or USER_ID), @CONTRIBUTOR_ID,
    and @Full Name into interactive styled mention pills with hover card triggers.
    Protects <code> and <pre> blocks from accidental mention conversion (e.g. @login_required).
    Uses single-pass replacement to prevent double-wrapping and regex collision.
    """
    if not text:
        return ""

    # Protect code blocks and inline code from mention replacement
    code_blocks = []

    def _preserve_code(m):
        code_blocks.append(m.group(0))
        return f"__AETHER_CODE_BLOCK_{len(code_blocks)-1}__"

    protected_text = re.sub(r'<(code|pre)\b[^>]*>[\s\S]*?</\1>', _preserve_code, text)

    # Transform strikethrough ~~text~~ into <del>text</del> (code blocks protected)
    protected_text = re.sub(r'~~(.*?)~~', r'<del>\1</del>', protected_text)

    # Transform mentions in prose
    text_with_mentions = MENTION_PATTERN.sub(_mention_replacer, protected_text)

    # Restore preserved code blocks
    if code_blocks:
        text_with_mentions = re.sub(
            r'__AETHER_CODE_BLOCK_(\d+)__',
            lambda m: code_blocks[int(m.group(1))],
            text_with_mentions
        )

    return text_with_mentions


def normalize_markdown_delimiters(text):
    """
    Normalizes markdown delimiters such as bold (**text **) and strikethrough (~~text ~~)
    where human authors accidentally include trailing/leading spaces inside the delimiter run.
    Ensures standard CommonMark parsers recognize them as valid formatting runs while strictly
    preserving code blocks and inline code.
    """
    if not text:
        return ""
    code_blocks = []

    def _preserve(m):
        code_blocks.append(m.group(0))
        return f"__AETHER_MD_CODE_{len(code_blocks)-1}__"

    # Match fenced code blocks (3+ backticks) and inline code spans (including double/multi-backtick spans)
    protected = re.sub(r'(`{3,}[\s\S]*?`{3,}|``[\s\S]*?``|`[^`\r\n]+`)', _preserve, str(text))

    # Normalize bold with trailing/leading inner spaces: ** word ** -> **word**
    protected = re.sub(
        r'\*\*([^\*\n]+?)\*\*',
        lambda m: f"**{m.group(1).strip()}**" if m.group(1).strip() else m.group(0),
        protected
    )
    # Normalize strikethrough: ~~ word ~~ -> ~~word~~
    protected = re.sub(
        r'~~([^~\n]+?)~~',
        lambda m: f"~~{m.group(1).strip()}~~" if m.group(1).strip() else m.group(0),
        protected
    )
    # Protect complex mentions @[Name](ID) from being consumed as markdown links
    protected = re.sub(r'@\[', r'@\\[', protected)

    # Restore preserved code blocks
    if code_blocks:
        protected = re.sub(
            r'__AETHER_MD_CODE_(\d+)__',
            lambda m: code_blocks[int(m.group(1))],
            protected
        )

    return protected


def normalize_markdown_blocks(text):
    """
    Ensures block-level markdown structures (lists, blockquotes) preceded or followed
    by paragraph text are recognized by Markdown parsers by inserting a blank line boundary.
    Also ensures transitions between unordered and ordered lists at the same indentation level
    are separated so they do not merge into a single list.
    Preserves lines inside fenced code blocks without modification.
    """
    if not text:
        return ""
    lines = text.split("\n")
    normalized_lines = []
    ul_marker = re.compile(r'^\s*[-*+]\s+')
    ol_marker = re.compile(r'^\s*\d+\.\s+')
    list_marker = re.compile(r'^\s*([-*+]|\d+\.)\s+')
    quote_marker = re.compile(r'^\s*>\s*')
    code_fence_marker = re.compile(r'^\s*`{3,}')
    in_code_block = False

    for i, line in enumerate(lines):
        if code_fence_marker.match(line):
            in_code_block = not in_code_block
            normalized_lines.append(line)
            continue

        if in_code_block:
            normalized_lines.append(line)
            continue

        prev = lines[i - 1] if i > 0 else ""
        if list_marker.match(line):
            if i > 0 and prev.strip() and not list_marker.match(prev):
                normalized_lines.append("")
            elif i > 0 and ((ul_marker.match(prev) and ol_marker.match(line)) or (ol_marker.match(prev) and ul_marker.match(line))):
                prev_indent = len(prev) - len(prev.lstrip(' '))
                line_indent = len(line) - len(line.lstrip(' '))
                if prev_indent == line_indent:
                    normalized_lines.append("")
        elif i > 0 and list_marker.match(prev) and line.strip() and not list_marker.match(line):
            normalized_lines.append("")
        elif quote_marker.match(line):
            if i > 0 and prev.strip() and not quote_marker.match(prev):
                normalized_lines.append("")
        elif i > 0 and quote_marker.match(prev) and line.strip() and not quote_marker.match(line):
            normalized_lines.append("")
        normalized_lines.append(line)
    return "\n".join(normalized_lines)


def normalize_markdown_list_indentation(text: str) -> str:
    """
    Normalizes 2-space indented list items to 4-space indentation so that CommonMark-style
    2-space nested lists are correctly recognized by Python-Markdown without flattening.
    Preserves lines inside fenced code blocks without modification.
    """
    if not text:
        return ""
    lines = text.split("\n")
    normalized = []
    list_marker = re.compile(r'^( +)([-*+]|\d+\.)\s+')
    code_fence_marker = re.compile(r'^\s*`{3,}')
    in_code_block = False

    for line in lines:
        if code_fence_marker.match(line):
            in_code_block = not in_code_block
            normalized.append(line)
            continue

        if in_code_block:
            normalized.append(line)
            continue

        m = list_marker.match(line)
        if m:
            leading_spaces = len(m.group(1))
            if leading_spaces % 2 == 0 and leading_spaces < 4:
                normalized.append('    ' * (leading_spaces // 2) + line.lstrip(' '))
                continue
        normalized.append(line)
    return "\n".join(normalized)


def normalize_standalone_task_brackets(text: str) -> str:
    """
    Normalize standalone task brackets: [ ] Task or [x] Task -> - [ ] Task / - [x] Task.
    Performs deterministic O(N) line-by-line scanning without regular expressions,
    completely eliminating polynomial ReDoS vulnerabilities (py/polynomial-redos).
    """
    if not text or '[' not in text:
        return text
    lines = text.splitlines(keepends=True)
    out = []
    for line in lines:
        stripped = line.lstrip(' \t')
        if (
            (stripped.startswith('[ ]') or stripped.startswith('[x]') or stripped.startswith('[X]'))
            and len(stripped) > 3
            and stripped[3] in (' ', '\t')
        ):
            out.append('- ' + stripped)
        else:
            out.append(line)
    return ''.join(out)


@register.filter(name='render_rich_text')
def render_rich_text(value):
    """
    Converts markdown and formatted text to sanitized safe HTML.
    Supports bold, italic, lists, code, quotes, links, and @mentions.
    Protects against XSS while allowing rich formatting.
    """
    if not value:
        return ""

    # Normalize delimiter spacing (e.g. **bold **) before parsing
    normalized_value = normalize_markdown_delimiters(value)

    # Normalize block boundaries (lists, quotes) without preceding blank lines
    normalized_value = normalize_markdown_blocks(normalized_value)

    # Normalize 2-space nested lists to 4-space indentation for Python-Markdown
    normalized_value = normalize_markdown_list_indentation(normalized_value)

    # Normalize standalone task brackets: [ ] Task or [x] Task -> - [ ] Task / - [x] Task (ReDoS-safe O(N) scan)
    normalized_value = normalize_standalone_task_brackets(normalized_value)

    # Parse markdown into HTML
    raw_html = markdown.markdown(
        normalized_value,
        extensions=['nl2br', 'extra', 'tables', 'fenced_code', 'sane_lists']
    )

    # Convert task checkboxes in lists (both standard <li> and paragraph-wrapped <li><p>)
    raw_html = re.sub(
        r'<li>(?:\s*<p>)?\s*\[ \]\s*',
        r'<li class="task-list-item flex items-center space-x-2 my-1 list-none"><input type="checkbox" disabled class="rounded border-slate-300 dark:border-zinc-700 text-aether-blue pointer-events-none mr-1.5" /> ',
        raw_html
    )
    raw_html = re.sub(
        r'<li>(?:\s*<p>)?\s*\[[xX]\]\s*',
        r'<li class="task-list-item flex items-center space-x-2 my-1 list-none"><input type="checkbox" checked disabled class="rounded border-slate-300 dark:border-zinc-700 text-aether-blue pointer-events-none mr-1.5" /> ',
        raw_html
    )

    # Convert task checkboxes in paragraph / newline contexts if any remain
    raw_html = re.sub(
        r'(?:<p>|<br\s*/?>|^)\s*-\s*\[ \]\s*([^<\n]+)',
        r'<div class="task-list-item flex items-center space-x-2 my-1"><input type="checkbox" disabled class="rounded border-slate-300 dark:border-zinc-700 text-aether-blue pointer-events-none mr-1.5" /> <span>\1</span></div>',
        raw_html
    )
    raw_html = re.sub(
        r'(?:<p>|<br\s*/?>|^)\s*-\s*\[[xX]\]\s*([^<\n]+)',
        r'<div class="task-list-item flex items-center space-x-2 my-1"><input type="checkbox" checked disabled class="rounded border-slate-300 dark:border-zinc-700 text-aether-blue pointer-events-none mr-1.5" /> <span class="line-through text-slate-400 dark:text-zinc-500">\1</span></div>',
        raw_html
    )

    # Transform @mentions into pills (code blocks protected)
    html_with_mentions = transform_mentions(raw_html)

    # Sanitize HTML using bleach
    cleaned_html = bleach.clean(
        html_with_mentions,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=ALLOWED_PROTOCOLS,
        strip=True
    )

    # Auto-link bare http:// and https:// URLs safely (skipping code/pre blocks and non-http schemes)
    def _set_link_attrs(attrs, new=False):
        attrs[(None, 'target')] = '_blank'
        attrs[(None, 'rel')] = 'noopener noreferrer'
        return attrs

    http_linker = bleach.Linker(
        url_re=re.compile(r'https?://[^\s<>"\'`]+', re.IGNORECASE),
        callbacks=[_set_link_attrs],
        skip_tags=['pre', 'code'],
        parse_email=False,
    )
    cleaned_html = http_linker.linkify(cleaned_html).strip()

    # Unwrap single paragraph <p>...</p> tags so inline messages don't inherit browser block margins
    if cleaned_html.startswith('<p>') and cleaned_html.endswith('</p>') and cleaned_html.count('<p>') == 1:
        cleaned_html = cleaned_html[3:-4].strip()

    return mark_safe(cleaned_html)


@register.filter(name='chat_preview')
def chat_preview(value, member_lookup=None):
    """
    Format a chat message (Message object or string) into a plain-text single-line preview:
    handles deleted messages, attachment-only summaries ('Shared a file' / 'Shared N files'),
    CALL_INVITE/CALL_ENDED payloads, structured mentions (@[Name](ID), @CID),
    legacy @email mentions (via authorized workspace member_lookup while preserving ordinary emails),
    and raw Markdown syntax before truncation.
    """
    if not value:
        return ""

    attachment_count = 0
    if hasattr(value, 'is_deleted'):
        if value.is_deleted:
            return "Message deleted"
        text = str(getattr(value, 'content', '') or '').strip()
        if not text:
            try:
                attachment_count = len(value.attachments.all())
            except Exception:
                attachment_count = 0
    else:
        text = str(value).strip()

    if not text:
        if attachment_count == 1:
            return "Shared a file"
        if attachment_count > 1:
            return f"Shared {attachment_count} files"
        return ""

    if text.startswith('CALL_INVITE:') or text.startswith('CALL_ENDED:'):
        from meetings.templatetags.meeting_tags import format_call_invite_summary
        return format_call_invite_summary(text)

    lookup = member_lookup if isinstance(member_lookup, dict) else {}

    def _resolve_structured_mention(match):
        label = match.group(1).strip()
        ident = match.group(2).strip()
        if lookup:
            resolved = (
                lookup.get(f"id:{ident}")
                or lookup.get(f"cid:{ident.upper()}")
                or (lookup.get(f"email:{label.lower()}") if '@' in label else None)
            )
            if resolved:
                return f"@{resolved}"
        return f"@{label}"

    def _resolve_email_mention(match):
        email_addr = match.group(1).strip().lower()
        resolved = lookup.get(f"email:{email_addr}") if lookup else None
        if resolved:
            return f"@{resolved}"
        return match.group(0)

    def _resolve_cid_mention(match):
        cid = match.group(1).strip().upper()
        resolved = lookup.get(f"cid:{cid}") if lookup else None
        if resolved:
            return f"@{resolved}"
        return match.group(0)

    # 1. Resolve structured @[Display Name](ID) mentions
    plain = re.sub(r'@\[([^\]]{1,80})\]\(([a-zA-Z0-9_-]{1,64})\)', _resolve_structured_mention, text)
    # 2. Resolve legacy @email@domain.tld mentions (ordinary email@domain.tld without leading @ is untouched)
    plain = re.sub(
        r'(?<![a-zA-Z0-9_.])@([a-zA-Z0-9_.+-]{1,64}@[a-zA-Z0-9-]{1,63}(?:\.[a-zA-Z0-9-]{1,63})+)',
        _resolve_email_mention,
        plain
    )
    # 3. Resolve @CID (5 digits + 1 letter) mentions
    plain = re.sub(r'(?<![a-zA-Z0-9_])@(\d{5}[A-Za-z])\b', _resolve_cid_mention, plain)
    # 4. Strip raw Markdown syntax while preserving readable text
    plain = re.sub(r'\[([^\]]{1,160})\]\([^)\s]{1,500}\)', r'\1', plain)
    plain = re.sub(r'```[a-zA-Z0-9_-]{0,20}\s*', ' ', plain)
    plain = plain.replace('```', ' ').replace('`', '')
    plain = re.sub(r'(?m)^\s{0,3}(?:#{1,6}\s+|>\s+|[-*+]\s+)', '', plain)
    plain = plain.replace('**', '').replace('__', '').replace('~~', '')
    plain = re.sub(r'(?<!\w)\*|\*(?!\w)', '', plain)
    plain = re.sub(r'\s+', ' ', plain).strip()
    return plain
