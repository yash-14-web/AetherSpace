"""
AetherSpace Core Security Utilities.
Provides centralized URL safety validation and open-redirect hardening.
"""

import re
import defusedxml.ElementTree as ET
from defusedxml import DefusedXmlException
from urllib.parse import urlparse, unquote
from django.shortcuts import redirect, resolve_url
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme


def safe_redirect_target(request, target, fallback=None):
    """
    Validates a candidate redirect target URL to eliminate Open Redirect vulnerabilities (py/url-redirection).
    Ensures that any destination is strictly bounded to the current application host and safe schemes.

    Args:
        request: HttpRequest instance providing host and scheme context.
        target: The candidate redirect URL (str, e.g. from 'next', 'HTTP_REFERER').
        fallback: Safe internal URL or view name if target is missing, external, or malformed.

    Returns:
        A validated safe internal redirect URL string.
    """
    # Determine the safe fallback URL string
    if fallback:
        try:
            safe_fallback = resolve_url(fallback)
        except Exception:
            safe_fallback = str(fallback)
    else:
        safe_fallback = "/"

    if not target or not isinstance(target, str):
        return safe_fallback

    clean_target = target.strip()
    if not clean_target:
        return safe_fallback

    # Reject control characters (prevent CRLF injection attacks)
    if "\r" in clean_target or "\n" in clean_target or "\0" in clean_target:
        return safe_fallback

    # Reject backslash variations and protocol-relative variations
    # e.g., \evil.example, /\evil.example, \\evil.example, https:\evil.example
    if clean_target.startswith("\\") or clean_target.startswith("/\\"):
        return safe_fallback

    # Unquote and check for obfuscated backslashes or protocol-relative schemes
    unquoted = unquote(clean_target).strip()
    double_unquoted = unquote(unquoted).strip()
    for check_str in (unquoted, double_unquoted):
        if (
            check_str.startswith("//")
            or check_str.startswith("\\")
            or check_str.startswith("/\\")
            or "\\" in check_str
        ):
            return safe_fallback

    # Check for dangerous schemes explicitly (javascript:, data:, vbscript:, file:)
    lower_target = clean_target.lower()
    for dangerous in ("javascript:", "data:", "vbscript:", "file:"):
        if lower_target.startswith(dangerous):
            return safe_fallback

    # Resolve allowed hosts dynamically from current request
    try:
        allowed_hosts = {request.get_host()}
    except Exception:
        return safe_fallback

    # Determine whether HTTPS is strictly required based on the incoming request
    require_https = request.is_secure()

    # Validate using Django's trusted url_has_allowed_host_and_scheme (positional arguments)
    if url_has_allowed_host_and_scheme(
        clean_target,
        allowed_hosts,
        require_https
    ):
        return clean_target

    return safe_fallback


def safe_redirect(request, target, fallback=None, **redirect_kwargs):
    """
    Validates target using security normalization and Django's url_has_allowed_host_and_scheme,
    and returns an HttpResponseRedirect.
    Structured with:
      A. Security normalization
      B. CodeQL-recognized positional validation
      C. Direct redirect sink
    Ensures that the redirect sink is immediately and recognizably guarded by
    url_has_allowed_host_and_scheme for CodeQL barrier recognition (CWE-601 / py/url-redirection).
    """
    if fallback:
        try:
            safe_fallback = resolve_url(fallback)
        except Exception:
            safe_fallback = str(fallback)
    else:
        safe_fallback = "/"

    try:
        allowed_hosts = {request.get_host()} if request and hasattr(request, "get_host") else None
    except Exception:
        allowed_hosts = None

    require_https = request.is_secure() if request and hasattr(request, "is_secure") else False

    # A. Security Normalization
    candidate = None
    if target and isinstance(target, str):
        cleaned = target.strip()
        # Reject control characters (CRLF / null bytes)
        if cleaned and not any(c in cleaned for c in ("\r", "\n", "\0")):
            # Reject backslash variations and protocol-relative variations
            if not (cleaned.startswith("\\") or cleaned.startswith("/\\")):
                unquoted = unquote(cleaned).strip()
                double_unquoted = unquote(unquoted).strip()
                if not any(
                    chk.startswith("//") or chk.startswith("\\") or chk.startswith("/\\") or "\\" in chk
                    for chk in (unquoted, double_unquoted)
                ):
                    lower_target = cleaned.lower()
                    if not any(lower_target.startswith(s) for s in ("javascript:", "data:", "vbscript:", "file:")):
                        candidate = cleaned

    # B. CodeQL-recognized validation & C. Direct redirect sink
    if candidate is not None:
        if url_has_allowed_host_and_scheme(candidate, allowed_hosts, require_https):
            return redirect(candidate, **redirect_kwargs)

    # Validated fallback redirect
    if safe_fallback and url_has_allowed_host_and_scheme(safe_fallback, allowed_hosts, require_https):
        return redirect(safe_fallback, **redirect_kwargs)

    return redirect("/", **redirect_kwargs)


def redirect_to_login_with_next(request, login_url_name: str = "accounts:login"):
    """
    Safely redirects an unauthenticated user to the login page, appending ?next=<path>
    only after strict normalization and positional validation via url_has_allowed_host_and_scheme.
    Guarantees that untrusted path values cannot trigger open redirection (CWE-601 / py/url-redirection).
    Directly guards candidate redirect values at the sink.
    """
    try:
        login_url = reverse(login_url_name)
    except Exception:
        login_url = "/accounts/login/"

    try:
        allowed_hosts = {request.get_host()} if request and hasattr(request, "get_host") else None
    except Exception:
        allowed_hosts = None

    require_https = request.is_secure() if request and hasattr(request, "is_secure") else False

    # A. Security Normalization of request path
    clean_path = None
    if request and hasattr(request, "path") and isinstance(request.path, str):
        raw_path = request.path.strip()
        # Must be an internal path starting with a single slash, not protocol-relative or backslash
        if (
            raw_path.startswith("/")
            and not raw_path.startswith("//")
            and not raw_path.startswith("/\\")
            and not any(c in raw_path for c in ("\r", "\n", "\0", "\\"))
        ):
            unquoted = unquote(raw_path).strip()
            double_unquoted = unquote(unquoted).strip()
            if not any(
                chk.startswith("//") or chk.startswith("/\\") or "\\" in chk
                for chk in (unquoted, double_unquoted)
            ):
                lower_p = raw_path.lower()
                if not any(lower_p.startswith(s) for s in ("javascript:", "data:", "vbscript:", "file:")):
                    # Positional validation of path
                    if url_has_allowed_host_and_scheme(raw_path, allowed_hosts, require_https):
                        clean_path = raw_path

    # B. Construct candidate login target only after path is verified safe
    candidate_target = None
    if clean_path is not None:
        candidate_target = f"{login_url}?next={clean_path}"

    # C. Direct CodeQL barrier guard on the exact sink value
    if candidate_target is not None:
        if url_has_allowed_host_and_scheme(candidate_target, allowed_hosts, require_https):
            return redirect(candidate_target)

    # Validated fallback to clean login URL
    if url_has_allowed_host_and_scheme(login_url, allowed_hosts, require_https):
        return redirect(login_url)

    return redirect("/accounts/login/")


def is_domain_match(hostname: str, allowed_domains: tuple[str, ...] | list[str] | set[str]) -> bool:
    """
    Authoritative domain check. Matches exact domain or valid subdomain suffix.
    Prevents incomplete URL substring sanitization (CWE-20 / py/incomplete-url-substring-sanitization)
    such as matching 'evil-github.com' or 'fakebox.com'.
    """
    if not hostname or not isinstance(hostname, str):
        return False
    norm_host = hostname.strip().lower().rstrip('.')
    for domain in allowed_domains:
        norm_domain = domain.strip().lower().rstrip('.')
        if norm_host == norm_domain or norm_host.endswith('.' + norm_domain):
            return True
    return False


def validate_external_url(url: str, allowed_schemes: tuple[str, ...] = ('http', 'https')) -> tuple[bool, str, str | None]:
    """
    Validates an external URL for storage, external linking, and launch.
    Ensures safe schemes, authoritative hostname parsing, no backslashes, control characters, or dangerous schemes.

    Returns:
        (is_valid: bool, cleaned_url: str, error_message: str | None)
    """
    if not url or not isinstance(url, str):
        return False, '', "URL is required."

    clean_url = url.strip()
    if not clean_url:
        return False, '', "URL cannot be empty."

    # Check for CRLF / null byte injection
    if '\r' in clean_url or '\n' in clean_url or '\0' in clean_url:
        return False, '', "URL contains illegal control characters."

    # Reject backslash variations
    if '\\' in clean_url:
        return False, '', "URL cannot contain backslashes."

    # Check unquoted representation for obfuscated backslashes or protocol-relative prefixes
    unquoted = unquote(clean_url).strip()
    double_unquoted = unquote(unquoted).strip()
    for check_str in (unquoted, double_unquoted):
        if '\\' in check_str or check_str.startswith('//') or check_str.startswith('/\\'):
            return False, '', "URL contains obfuscated or unsafe path characters."

    # Reject dangerous schemes explicitly
    lower_url = clean_url.lower()
    for dangerous in ("javascript:", "data:", "vbscript:", "file:", "about:", "blob:"):
        if lower_url.startswith(dangerous):
            return False, '', f"The '{dangerous.rstrip(':')}' scheme is not permitted."

    try:
        parsed = urlparse(clean_url)
    except Exception:
        return False, '', "Malformed URL."

    if parsed.scheme.lower() not in allowed_schemes:
        allowed_list = ", ".join(s.upper() for s in allowed_schemes)
        return False, '', f"URL must use an allowed scheme ({allowed_list})."

    # Hostname must be present and valid
    hostname = parsed.hostname
    if not hostname:
        return False, '', "URL must contain a valid domain name."

    # Enforce basic hostname length & characters (RFC 1035)
    if len(hostname) > 253 or ' ' in hostname:
        return False, '', "Invalid domain name in URL."

    # Verify port if provided
    try:
        if parsed.port is not None and not (1 <= parsed.port <= 65535):
            return False, '', "Invalid port number in URL."
    except ValueError:
        return False, '', "Invalid port number in URL."

    return True, clean_url, None


def is_safe_external_url(url: str, allowed_schemes: tuple[str, ...] = ('http', 'https')) -> bool:
    """Returns True if the URL passes validate_external_url."""
    is_valid, _, _ = validate_external_url(url, allowed_schemes=allowed_schemes)
    return is_valid


def validate_image_url(url: str) -> tuple[bool, str, str | None]:
    """
    Validates external image URLs (avatars, banners, logos).
    Supports http/https schemes, preset identifiers, and local /media/ paths.
    Automatically normalizes domain-only strings to https:// if valid.
    Rejects dangerous schemes (javascript:, data:, file:), backslashes, control characters.
    """
    if not url or not isinstance(url, str):
        return False, '', "Image URL is required."

    clean_url = url.strip()
    if not clean_url:
        return False, '', "Image URL cannot be empty."

    # Check for preset or media
    if clean_url.startswith('preset:') or clean_url.startswith('/media/'):
        return True, clean_url, None

    if '\r' in clean_url or '\n' in clean_url or '\0' in clean_url or '\\' in clean_url:
        return False, '', "URL contains invalid or dangerous characters."

    lower_url = clean_url.lower()
    for dangerous in ("javascript:", "data:", "vbscript:", "file:", "about:", "blob:"):
        if lower_url.startswith(dangerous):
            return False, '', "Dangerous URL scheme is not allowed."

    try:
        parsed = urlparse(clean_url)
    except Exception:
        return False, '', "Malformed URL."

    # If no scheme was provided, e.g. "example.com/avatar.jpg"
    if not parsed.scheme:
        clean_url = 'https://' + clean_url
        try:
            parsed = urlparse(clean_url)
        except Exception:
            return False, '', "Malformed URL."

    if parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname:
        return False, '', "Please enter a valid HTTP or HTTPS image URL."

    return True, clean_url, None


SAFE_SVG_NAMESPACES = frozenset({
    '',
    'http://www.w3.org/2000/svg',
    'http://www.w3.org/1999/xlink',
})

SAFE_SVG_TAGS = frozenset({
    'svg', 'g', 'defs', 'title', 'desc', 'metadata', 'symbol',
    'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon',
    'text', 'tspan',
    'lineargradient', 'radialgradient', 'stop', 'clippath', 'mask', 'pattern',
    'filter', 'fegaussianblur', 'feoffset', 'feblend', 'fecolormatrix',
    'femerge', 'femergenode', 'fedropshadow',
})

SVG_REFERENCE_ATTRS = frozenset({
    'href', 'src', 'action', 'formaction', 'poster', 'cite', 'data',
})


def _split_xml_name(name: str) -> tuple[str, str]:
    if name.startswith('{') and '}' in name:
        namespace, local = name[1:].split('}', 1)
        return namespace, local.lower()
    return '', name.lower()


def _is_safe_svg_ref(value: str) -> bool:
    """Allow only internal SVG fragment references (#id) or safe fragment url(#id)."""
    clean = re.sub(r'[\x00-\x20]+', '', value.strip()).lower()
    if not clean:
        return True
    if clean.startswith('#'):
        return len(clean) > 1 and '//' not in clean
    return False


def validate_svg_bytes(svg_bytes: bytes) -> tuple[bool, str | None]:
    """
    Validate uploaded SVG bytes using strict XML parsing and an element/attribute allowlist.
    Rejects scripts, event handlers, foreign namespaces, DTD/entity declarations,
    dangerous CSS directives, and external references rather than mutating untrusted markup.
    """
    if not svg_bytes:
        return False, "SVG file is empty."

    if b'\x00' in svg_bytes:
        return False, "SVG file contains invalid binary null bytes."

    try:
        svg_text = svg_bytes.decode('utf-8').lstrip('\ufeff').strip()
    except UnicodeDecodeError:
        return False, "SVG file must be valid UTF-8 XML text."

    if not svg_text:
        return False, "SVG file is empty."

    # Strip optional single leading XML declaration cleanly in O(N) without regex backtracking
    body_text = svg_text
    if len(svg_text) > 5 and svg_text[:5].lower() == '<?xml' and svg_text[5].isspace():
        decl_end = svg_text.find('?>', 6)
        if decl_end != -1:
            body_text = svg_text[decl_end + 2:].lstrip()
    lower_body = body_text.lower()
    if '<!doctype' in lower_body or '<!entity' in lower_body or '<?' in body_text:
        return False, "SVG files containing DTD declarations or processing instructions are rejected for security."

    try:
        root = ET.fromstring(body_text)
    except (ET.ParseError, DefusedXmlException, ValueError):
        return False, "SVG file is malformed or invalid XML."

    root_ns, root_tag = _split_xml_name(root.tag)
    if root_tag != 'svg' or root_ns not in SAFE_SVG_NAMESPACES:
        return False, "Uploaded file must have a valid <svg> root element."

    for elem in root.iter():
        elem_ns, elem_tag = _split_xml_name(elem.tag)
        if elem_ns not in SAFE_SVG_NAMESPACES or elem_tag not in SAFE_SVG_TAGS:
            return False, f"SVG element '<{elem_tag}>' is not permitted for security reasons."

        for raw_attr, raw_val in elem.attrib.items():
            attr_ns, attr_local = _split_xml_name(raw_attr)
            if attr_ns not in SAFE_SVG_NAMESPACES:
                return False, f"SVG attribute namespace '{attr_ns}' is not permitted."

            if attr_local.startswith('on'):
                return False, f"SVG event handler attribute '{attr_local}' is not permitted."

            val_str = str(raw_val)
            compact_val = re.sub(r'[\x00-\x20]+', '', val_str).lower()

            for dangerous in ('javascript:', 'vbscript:', 'expression(', 'data:text/html', 'data:image/svg+xml'):
                if dangerous in compact_val:
                    return False, "SVG attributes containing active script payloads are rejected."

            if attr_local in SVG_REFERENCE_ATTRS and not _is_safe_svg_ref(val_str):
                return False, f"External or non-fragment reference in SVG '{attr_local}' attribute is not permitted."

            if attr_local == 'style':
                compact_css = re.sub(r'/\*.*?\*/', '', compact_val)
                for blocked_css in ('url(', '@import', 'expression(', 'javascript:', 'vbscript:', 'data:', 'http:', 'https:', '-moz-binding', 'behavior:'):
                    if blocked_css in compact_css:
                        return False, "SVG inline styles referencing external resources or scripts are rejected."
            elif 'url(' in compact_val:
                # Only allow local fragment references like fill="url(#gradientId)"
                url_targets = re.findall(r'url\(([^)]*)\)', compact_val)
                for target in url_targets:
                    unquoted = target.strip('\'"')
                    if not unquoted.startswith('#') or len(unquoted) <= 1:
                        return False, "External URL references inside SVG attributes are not permitted."

    return True, None
