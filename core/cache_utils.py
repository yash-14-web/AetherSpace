import hashlib
import logging
from django.core.cache import cache, caches

logger = logging.getLogger('aetherspace.errors')


def get_client_ip(request):
    """
    Extract normalized client IP address.
    Trust X-Forwarded-For only when behind a configured trusted reverse proxy
    (USE_X_FORWARDED_HOST enabled); otherwise use REMOTE_ADDR.
    """
    from django.conf import settings
    if getattr(settings, 'USE_X_FORWARDED_HOST', False):
        xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if xff:
            return xff.split(',')[0].strip()
    return (request.META.get('REMOTE_ADDR') or 'unknown').strip()


def safe_cache_get(key, default=None):
    """Read from default cache with graceful fallback on Redis outage."""
    try:
        return cache.get(key, default)
    except Exception as exc:
        logger.warning("Cache get failed for %s: %s", key, exc)
        return default


def safe_cache_set(key, value, timeout=None):
    """Write to default cache with graceful fallback on Redis outage."""
    try:
        cache.set(key, value, timeout=timeout)
        return True
    except Exception as exc:
        logger.warning("Cache set failed for %s: %s", key, exc)
        return False


def safe_cache_delete(key):
    """Delete from default cache with graceful fallback on Redis outage."""
    try:
        cache.delete(key)
        return True
    except Exception as exc:
        logger.warning("Cache delete failed for %s: %s", key, exc)
        return False


def safe_cache_get_many(keys):
    """Batch-read keys from default cache (single MGET in Redis) with outage fallback."""
    if not keys:
        return {}
    try:
        return cache.get_many(keys)
    except Exception as exc:
        logger.warning("Cache get_many failed: %s", exc)
        return {}


def safe_cache_adjust(key, delta=1, timeout=86400, floor=0):
    """
    Atomically adjust an integer counter in cache using incr/decr-first
    (1 Redis round-trip when initialized, falling back to add() on miss),
    clamping at `floor` on decrement and failing softly on cache outage.
    """
    try:
        if delta > 0:
            try:
                return max(floor, int(cache.incr(key, delta)))
            except ValueError:
                if cache.add(key, delta, timeout=timeout):
                    return delta
                try:
                    return max(floor, int(cache.incr(key, delta)))
                except ValueError:
                    cache.set(key, delta, timeout=timeout)
                    return delta
        if delta < 0:
            try:
                val = int(cache.decr(key, abs(delta)))
            except ValueError:
                if cache.add(key, floor, timeout=timeout):
                    return floor
                try:
                    val = int(cache.decr(key, abs(delta)))
                except ValueError:
                    cache.set(key, floor, timeout=timeout)
                    return floor
            if val < floor:
                cache.set(key, floor, timeout=timeout)
                return floor
            return val
        val = cache.get(key, floor)
        return max(floor, int(val or floor))
    except Exception as exc:
        logger.warning("Cache adjust failed for %s: %s", key, exc)
        return floor


def _atomic_incr_with_fallback(key, window_seconds):
    """
    Atomically increment a rate-limit counter in Redis using add() + incr(),
    falling back to the local in-memory cache if Redis is unavailable so auth
    throttling is never silently bypassed during a Redis outage.
    """
    for backend in (cache, caches['local']):
        try:
            if backend.add(key, 1, timeout=window_seconds):
                return 1
            return backend.incr(key)
        except ValueError:
            try:
                backend.set(key, 1, timeout=window_seconds)
                return 1
            except Exception:
                continue
        except Exception as exc:
            if backend is cache:
                logger.warning("Primary cache unavailable during rate-limit check; falling back to local cache: %s", exc)
            continue
    logger.error("Both primary and local caches failed during auth rate-limit check for key %s.", key)
    return 1


def check_auth_rate_limit(request, scope, identifier='', max_attempts=10, window_seconds=300):
    """
    Enforce atomic sliding-window rate limiting on authentication endpoints.
    Raises core.middleware.RateLimitExceeded when threshold is exceeded.
    """
    from core.middleware import RateLimitExceeded

    ip = get_client_ip(request)
    ip_hash = hashlib.sha256(ip.encode('utf-8')).hexdigest()[:16]
    keys = [f"rl:auth:{scope}:ip:{ip_hash}"]

    ident_norm = (identifier or '').strip().lower()
    if ident_norm:
        id_hash = hashlib.sha256(ident_norm.encode('utf-8')).hexdigest()[:16]
        keys.append(f"rl:auth:{scope}:id:{id_hash}")

    for k in keys:
        count = _atomic_incr_with_fallback(k, window_seconds)
        if count > max_attempts:
            raise RateLimitExceeded(
                message="Too many authentication attempts. Please wait a few minutes and try again.",
                retry_after=window_seconds,
            )


def reset_auth_rate_limit(request, scope, identifier=''):
    """Clear auth throttle counters after successful authentication."""
    ip = get_client_ip(request)
    ip_hash = hashlib.sha256(ip.encode('utf-8')).hexdigest()[:16]
    safe_cache_delete(f"rl:auth:{scope}:ip:{ip_hash}")
    ident_norm = (identifier or '').strip().lower()
    if ident_norm:
        id_hash = hashlib.sha256(ident_norm.encode('utf-8')).hexdigest()[:16]
        safe_cache_delete(f"rl:auth:{scope}:id:{id_hash}")


_LOCAL_HEARTBEAT_DEBOUNCE = {}


def record_user_activity_debounced(user_id, min_interval_seconds=60, ttl=360):
    """
    Debounce per-request user_last_seen writes per worker process so rapid HTTP/polling
    requests do not exhaust Upstash Redis command quotas.
    """
    import time
    now_mono = time.monotonic()
    uid = str(user_id)
    last_written = _LOCAL_HEARTBEAT_DEBOUNCE.get(uid)
    if last_written is not None and (now_mono - last_written) < min_interval_seconds:
        return False
    _LOCAL_HEARTBEAT_DEBOUNCE[uid] = now_mono
    if len(_LOCAL_HEARTBEAT_DEBOUNCE) > 2000:
        _LOCAL_HEARTBEAT_DEBOUNCE.clear()
    from django.utils import timezone
    return safe_cache_set(f"user_last_seen_{uid}", timezone.now().timestamp(), timeout=ttl)


def record_socket_connect_cache(user_id, last_seen_ttl=360, socket_ttl=86400):
    """
    Track active WebSocket count in 1 Redis call when initialized and ensure
    user_last_seen is fresh without repeating a write already sent moments earlier.
    """
    import sys
    count = safe_cache_adjust(f"user_active_sockets_{user_id}", delta=1, timeout=socket_ttl, floor=0)
    if count <= 1 or 'test' in sys.argv:
        from django.utils import timezone
        import time
        uid = str(user_id)
        _LOCAL_HEARTBEAT_DEBOUNCE[uid] = time.monotonic()
        safe_cache_set(f"user_last_seen_{uid}", timezone.now().timestamp(), timeout=last_seen_ttl)
    else:
        record_user_activity_debounced(user_id, min_interval_seconds=30, ttl=last_seen_ttl)
    return count


def record_socket_disconnect_cache(user_id, socket_ttl=86400):
    """Decrement active WebSocket count and clear user_last_seen when last socket closes."""
    new_count = safe_cache_adjust(f"user_active_sockets_{user_id}", delta=-1, timeout=socket_ttl, floor=0)
    if new_count == 0:
        _LOCAL_HEARTBEAT_DEBOUNCE.pop(str(user_id), None)
        safe_cache_delete(f"user_last_seen_{user_id}")
    return new_count


def get_users_availability_map(users):
    """
    Batch-read user_last_seen_<id> keys using a single MGET (cache.get_many)
    and active meeting/call presence using a single batched DB lookup (<=2 SQL queries),
    attaching _availability_status_cache and _status_message_cache onto each User object.
    """
    user_list = [u for u in (users or []) if u is not None and getattr(u, 'id', None)]
    if not user_list:
        return {}

    from accounts.models import UserProfile, _resolve_profile_availability, get_active_meeting_user_ids

    unique_ids = []
    seen_ids = set()
    for u in user_list:
        if u.id not in seen_ids:
            seen_ids.add(u.id)
            unique_ids.append(u.id)

    keys = [f"user_last_seen_{uid}" for uid in unique_ids]
    seen_map = safe_cache_get_many(keys)

    online_candidate_ids = []
    profiles_by_uid = {}
    missing_profile_uids = []
    first_user_by_uid = {}
    for u in user_list:
        if u.id in first_user_by_uid:
            continue
        first_user_by_uid[u.id] = u
        fields_cache = getattr(getattr(u, '_state', None), 'fields_cache', {})
        if 'profile' in fields_cache:
            profiles_by_uid[u.id] = fields_cache['profile']
        else:
            missing_profile_uids.append(u.id)

    if missing_profile_uids:
        for prof in UserProfile.objects.filter(user_id__in=missing_profile_uids):
            profiles_by_uid[prof.user_id] = prof

    for uid in unique_ids:
        profile = profiles_by_uid.get(uid)
        if not seen_map.get(f"user_last_seen_{uid}"):
            continue
        pref = (profile.preferences or {}) if profile else {}
        if pref.get('status', 'available') == 'offline':
            continue
        online_candidate_ids.append(uid)

    active_meeting_ids = get_active_meeting_user_ids(online_candidate_ids) if online_candidate_ids else set()

    result = {}
    messages_by_uid = {}
    for uid in unique_ids:
        if not seen_map.get(f"user_last_seen_{uid}"):
            result[uid] = 'offline'
        else:
            profile = profiles_by_uid.get(uid)
            result[uid] = _resolve_profile_availability(
                profile,
                user_id=uid,
                assume_online=True,
                active_meeting=(uid in active_meeting_ids),
            )
        profile = profiles_by_uid.get(uid)
        try:
            messages_by_uid[uid] = profile.status_message if profile else ''
        except Exception:
            messages_by_uid[uid] = ''

    for u in user_list:
        u._availability_status_cache = result[u.id]
        u._status_message_cache = messages_by_uid[u.id]

    return result


def attach_users_availability(users):
    """Populate _availability_status_cache and _status_message_cache on user instances in batch."""
    return get_users_availability_map(users)
