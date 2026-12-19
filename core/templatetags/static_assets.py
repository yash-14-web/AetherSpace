import hashlib
import os
from pathlib import Path
from django import template
from django.conf import settings

register = template.Library()

_ASSET_VERSION_CACHE = {}


def _resolve_static_file_path(relative_path: str):
    norm = (relative_path or '').strip().lstrip('/\\').replace('\\', '/')
    if not norm or '..' in norm.split('/'):
        return None, norm

    candidates = []
    static_dirs = getattr(settings, 'STATICFILES_DIRS', None) or []
    for sdir in static_dirs:
        candidates.append(Path(sdir) / norm)
    base_dir = getattr(settings, 'BASE_DIR', None)
    if base_dir:
        candidates.append(Path(base_dir) / 'static' / norm)
    static_root = getattr(settings, 'STATIC_ROOT', None)
    if static_root:
        candidates.append(Path(static_root) / norm)

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate, norm
        except OSError:
            continue
    return None, norm


@register.simple_tag
def asset_version(relative_path: str) -> str:
    """
    Return a deterministic 12-character SHA-256 content hash for a static asset.
    Reuses cached hash while file mtime_ns and size match, and updates automatically
    whenever the underlying CSS or JavaScript file changes on disk.
    """
    path_obj, norm = _resolve_static_file_path(relative_path)
    if path_obj is None:
        return '1'

    try:
        st = path_obj.stat()
        sig = (st.st_mtime_ns, st.st_size)
        cached = _ASSET_VERSION_CACHE.get(norm)
        if cached and cached[0] == sig:
            return cached[1]

        digest = hashlib.sha256()
        with open(path_obj, 'rb') as fh:
            for chunk in iter(lambda: fh.read(65536), b''):
                digest.update(chunk)
        short_hash = digest.hexdigest()[:12]
        _ASSET_VERSION_CACHE[norm] = (sig, short_hash)
        return short_hash
    except OSError:
        return '1'
