"""
Centralized, read-only Brevo REST API monitoring client (Phase 1C.1).

Security & Reliability Guarantees:
- Server-side HTTPS GET requests only, with strict TLS certificate verification.
- 3-second request timeout so provider slowness never stalls Admin Panel requests.
- Reads BREVO_API_KEY exclusively from Django settings / environment; never logs or exposes it.
- Strips all personal/identifying fields from /v3/account responses.
- Never fabricates zeros for unavailable metrics (returns None when unknown).
- Caches account info (6h) and date-keyed transactional statistics (15m) in Django cache
  (Upstash Redis in production) with graceful fallback when cache or Brevo is unavailable.
- Preserves last successful snapshot for outage display and enforces a 60s manual refresh cooldown.
"""

from datetime import datetime
import json
import logging
import ssl
import urllib.error
import urllib.request

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

BREVO_API_BASE = 'https://api.brevo.com/v3'
REQUEST_TIMEOUT_SECONDS = 3
STATS_CACHE_TTL_SECONDS = 15 * 60      # 15 minutes
ACCOUNT_CACHE_TTL_SECONDS = 15 * 60    # 15 minutes (synced with transactional stats)
SNAPSHOT_CACHE_TTL_SECONDS = 7 * 86400 # 7 days (stale outage fallback)
REFRESH_COOLDOWN_SECONDS = 60
REFRESH_LOCK_TTL_SECONDS = 15

CACHE_KEY_ACCOUNT = 'brevo:account:v1'
CACHE_KEY_LAST_SNAPSHOT = 'brevo:snapshot:last:v1'
CACHE_KEY_LAST_FAILURE = 'brevo:snapshot:failure:v1'
CACHE_KEY_ACCOUNT_BACKOFF = 'brevo:account:backoff:v1'
CACHE_KEY_REFRESH_COOLDOWN = 'brevo:refresh:cooldown:v1'
CACHE_KEY_REFRESH_LOCK = 'brevo:refresh:lock:v1'


def _stats_cache_key(prefix, report_date_str):
    return f'brevo:stats:{prefix}:{report_date_str}:v1'


def _safe_cache_get(key, default=None):
    try:
        val = cache.get(key)
        return default if val is None else val
    except Exception as exc:
        logger.warning('Brevo monitoring cache get unavailable (%s)', type(exc).__name__)
        return default


def _safe_cache_set(key, value, timeout):
    try:
        cache.set(key, value, timeout=timeout)
    except Exception as exc:
        logger.warning('Brevo monitoring cache set unavailable (%s)', type(exc).__name__)


def _safe_cache_add(key, value, timeout):
    try:
        return bool(cache.add(key, value, timeout=timeout))
    except Exception:
        return True  # Proceed cleanly when cache is unavailable


def _safe_cache_delete(key):
    try:
        cache.delete(key)
    except Exception:
        pass


def _get_api_key():
    return str(getattr(settings, 'BREVO_API_KEY', '') or '').strip()


def _brevo_get(path, api_key):
    """Execute a strict TLS read-only GET request against api.brevo.com."""
    url = f'{BREVO_API_BASE}{path}'
    req = urllib.request.Request(
        url,
        headers={'api-key': api_key, 'accept': 'application/json'},
        method='GET',
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS, context=ctx) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return resp.status, data, None
    except urllib.error.HTTPError as exc:
        code = int(exc.code or 0)
        if code == 401:
            return 401, None, 'unauthorized'
        if code == 403:
            return 403, None, 'forbidden'
        if code == 429:
            return 429, None, 'rate_limited'
        return code, None, f'http_{code}'
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, None, 'provider_unavailable'


def _sanitize_account_payload(raw_data, daily_limit, soft_limit):
    """Extract only non-personal plan, relay, and credit metrics from /v3/account."""
    if not isinstance(raw_data, dict):
        return None

    plans = raw_data.get('plan') or []
    selected_plan = plans[0] if isinstance(plans, list) and plans and isinstance(plans[0], dict) else {}
    plan_type = str(selected_plan.get('type') or '').strip().lower() or None
    credits_type = str(selected_plan.get('creditsType') or '').strip() or None
    raw_credits = selected_plan.get('credits')
    credits_value = raw_credits if isinstance(raw_credits, (int, float)) and not isinstance(raw_credits, bool) else None

    relay = raw_data.get('relay')
    relay_enabled = bool(relay.get('enabled')) if isinstance(relay, dict) and 'enabled' in relay else None

    # Only interpret credits as remaining daily send allowance when plan semantics match verified contract
    credits_interpretable = (
        plan_type == 'free'
        and credits_type == 'sendLimit'
        and credits_value is not None
        and daily_limit > 0
    )
    if credits_interpretable:
        estimated_used = max(0, int(round(daily_limit - credits_value)))
        utilization_pct = round(min(100.0, (estimated_used / daily_limit) * 100.0), 2)
    else:
        estimated_used = None
        utilization_pct = None

    return {
        'plan_type': plan_type,
        'plan_label': plan_type.capitalize() if plan_type else 'Unavailable',
        'credits_type': credits_type,
        'credits': int(credits_value) if credits_value is not None else None,
        'credits_interpretable': credits_interpretable,
        'daily_limit': daily_limit,
        'soft_limit': soft_limit,
        'estimated_used': estimated_used,
        'utilization_pct': utilization_pct,
        'relay_enabled': relay_enabled,
        'soft_cap_pct': round(min(100.0, (soft_limit / daily_limit) * 100.0), 1) if daily_limit > 0 else 90.0,
    }


def _sanitize_agg_stats(raw_data):
    """Extract sanitized transactional stats from /v3/smtp/statistics/aggregatedReport."""
    if not isinstance(raw_data, dict):
        return None

    def _num(key):
        val = raw_data.get(key)
        return int(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None

    requests_count = _num('requests')
    delivered_count = _num('delivered')
    if requests_count is not None and requests_count > 0 and delivered_count is not None:
        delivery_rate_pct = round((delivered_count / requests_count) * 100.0, 1)
    else:
        delivery_rate_pct = None

    return {
        'requests': requests_count,
        'delivered': delivered_count,
        'delivery_rate_pct': delivery_rate_pct,
        'hard_bounces': _num('hardBounces'),
        'soft_bounces': _num('softBounces'),
        'blocked': _num('blocked'),
        'invalid': _num('invalid'),
        'spam_reports': _num('spamReports'),
        'unsubscribed': _num('unsubscribed'),
        'deferred': _num('deferred'),
        'errors': _num('error'),
        'opens': _num('opens'),
        'unique_opens': _num('uniqueOpens'),
        'clicks': _num('clicks'),
        'unique_clicks': _num('uniqueClicks'),
        'loaded_by_proxy': _num('loadedByProxy'),
    }


def _sanitize_daily_stats(raw_data, report_date_str):
    """Extract sanitized daily unique counts from /v3/smtp/statistics/reports."""
    if not isinstance(raw_data, dict):
        return None
    reports = raw_data.get('reports') or []
    match = None
    if isinstance(reports, list):
        for entry in reports:
            if isinstance(entry, dict) and entry.get('date') == report_date_str:
                match = entry
                break
        if match is None and reports and isinstance(reports[0], dict):
            match = reports[0]
    if not match:
        return None
    u_opens = match.get('uniqueOpens')
    u_clicks = match.get('uniqueClicks')
    return {
        'unique_opens': int(u_opens) if isinstance(u_opens, (int, float)) and not isinstance(u_opens, bool) else None,
        'unique_clicks': int(u_clicks) if isinstance(u_clicks, (int, float)) and not isinstance(u_clicks, bool) else None,
    }


def _base_response(*, status, status_label, notice, report_date_str, daily_limit, soft_limit, last_synced_at=None, is_stale=False, account=None, stats=None, daily_stats=None, cooldown_active=False, from_cooldown=False):
    return {
        'status': status,  # connected | partial | cached | missing_key | rate_limited | unavailable
        'status_label': status_label,
        'notice': notice,
        'report_date': report_date_str,
        'daily_limit': daily_limit,
        'soft_limit': soft_limit,
        'soft_cap_pct': round(min(100.0, (soft_limit / daily_limit) * 100.0), 1) if daily_limit > 0 else 90.0,
        'last_synced_at': last_synced_at,
        'is_stale': is_stale,
        'cooldown_active': cooldown_active,
        'from_cooldown': from_cooldown,
        'account': account,
        'stats': stats,
        'daily_stats': daily_stats,
    }


def get_brevo_monitoring_snapshot(*, force_refresh=False, report_date=None):
    """
    Return sanitized Brevo provider monitoring snapshot for Platform Admin UI.
    Never raises on API or Redis outages; never returns credentials or personal info.
    """
    now_utc = timezone.now()
    report_date_str = (report_date or now_utc.strftime('%Y-%m-%d'))
    daily_limit = int(getattr(settings, 'BREVO_DAILY_LIMIT', 300) or 300)
    soft_limit = int(getattr(settings, 'BREVO_DAILY_SOFT_LIMIT', 270) or 270)

    api_key = _get_api_key()
    if not api_key:
        return _base_response(
            status='missing_key',
            status_label='API key missing',
            notice='BREVO_API_KEY is not configured. Provider metrics are unavailable; AetherSpace local logs remain active.',
            report_date_str=report_date_str,
            daily_limit=daily_limit,
            soft_limit=soft_limit,
        )

    cooldown_active = bool(_safe_cache_get(CACHE_KEY_REFRESH_COOLDOWN))
    if force_refresh and cooldown_active:
        last_snap = _safe_cache_get(CACHE_KEY_LAST_SNAPSHOT)
        if last_snap:
            resp = dict(last_snap)
            resp['cooldown_active'] = True
            resp['from_cooldown'] = True
            resp['notice'] = 'Refresh cooldown active (60 seconds). Showing the most recent synced snapshot.'
            return resp
        last_failure = _safe_cache_get(CACHE_KEY_LAST_FAILURE)
        if last_failure:
            resp = dict(last_failure)
            resp['cooldown_active'] = True
            resp['from_cooldown'] = True
            resp['notice'] = f"Refresh cooldown active (60 seconds). {last_failure.get('notice', 'No synced snapshot is available yet.')}"
            return resp
        return _base_response(
            status='unavailable',
            status_label='Cooldown active',
            notice='Refresh cooldown active (60 seconds). No synced snapshot is available yet.',
            report_date_str=report_date_str,
            daily_limit=daily_limit,
            soft_limit=soft_limit,
            cooldown_active=True,
            from_cooldown=True,
        )

    agg_key = _stats_cache_key('agg', report_date_str)
    daily_key = _stats_cache_key('daily', report_date_str)

    cached_account = None if force_refresh else _safe_cache_get(CACHE_KEY_ACCOUNT)
    cached_agg = None if force_refresh else _safe_cache_get(agg_key)
    cached_daily = None if force_refresh else _safe_cache_get(daily_key)

    if cached_account is not None and cached_agg is not None:
        last_snap = _safe_cache_get(CACHE_KEY_LAST_SNAPSHOT) or {}
        return _base_response(
            status='connected',
            status_label='Connected',
            notice='Serving cached Brevo telemetry (refreshes every 15 minutes).',
            report_date_str=report_date_str,
            daily_limit=daily_limit,
            soft_limit=soft_limit,
            last_synced_at=last_snap.get('last_synced_at'),
            is_stale=False,
            account=cached_account,
            stats=cached_agg,
            daily_stats=cached_daily,
            cooldown_active=cooldown_active,
        )

    # Prevent post-refresh redirect GETs / repeated loads from hammering Brevo during active failure backoff
    if not force_refresh:
        account_backoff = _safe_cache_get(CACHE_KEY_ACCOUNT_BACKOFF)
        if cached_agg is not None and cached_account is None and account_backoff:
            last_snap = _safe_cache_get(CACHE_KEY_LAST_SNAPSHOT) or {}
            return _base_response(
                status='partial',
                status_label='Partial access',
                notice=account_backoff.get('notice', 'Account endpoint unavailable. Transactional reports remain available; credits are unavailable.'),
                report_date_str=report_date_str,
                daily_limit=daily_limit,
                soft_limit=soft_limit,
                last_synced_at=last_snap.get('last_synced_at'),
                is_stale=False,
                account=None,
                stats=cached_agg,
                daily_stats=cached_daily,
                cooldown_active=cooldown_active,
            )
        last_failure = _safe_cache_get(CACHE_KEY_LAST_FAILURE)
        if last_failure:
            resp = dict(last_failure)
            resp['cooldown_active'] = cooldown_active
            return resp

    # Prevent simultaneous duplicate upstream refreshes even when no snapshot exists
    got_lock = _safe_cache_add(CACHE_KEY_REFRESH_LOCK, '1', REFRESH_LOCK_TTL_SECONDS)
    if not got_lock:
        last_snap = _safe_cache_get(CACHE_KEY_LAST_SNAPSHOT)
        if last_snap:
            resp = dict(last_snap)
            resp['cooldown_active'] = cooldown_active
            resp['from_cooldown'] = True
            resp['notice'] = 'A Brevo refresh is already in progress. Showing the most recent saved snapshot.'
            return resp
        return _base_response(
            status='unavailable',
            status_label='Sync in progress',
            notice='A Brevo refresh is already in progress. No synced snapshot is available yet.',
            report_date_str=report_date_str,
            daily_limit=daily_limit,
            soft_limit=soft_limit,
            cooldown_active=cooldown_active,
            from_cooldown=True,
        )

    try:
        account_data = cached_account
        account_err = None
        if account_data is None:
            _, raw_acc, account_err = _brevo_get('/account', api_key)
            if account_err is None and raw_acc is not None:
                account_data = _sanitize_account_payload(raw_acc, daily_limit, soft_limit)
                _safe_cache_set(CACHE_KEY_ACCOUNT, account_data, ACCOUNT_CACHE_TTL_SECONDS)

        agg_data = cached_agg
        agg_err = None
        if agg_data is None:
            _, raw_agg, agg_err = _brevo_get(
                f'/smtp/statistics/aggregatedReport?startDate={report_date_str}&endDate={report_date_str}',
                api_key,
            )
            if agg_err is None and raw_agg is not None:
                agg_data = _sanitize_agg_stats(raw_agg)
                _safe_cache_set(agg_key, agg_data, STATS_CACHE_TTL_SECONDS)

        daily_data = cached_daily
        if daily_data is None and agg_err is None:
            _, raw_daily, daily_err = _brevo_get(
                f'/smtp/statistics/reports?startDate={report_date_str}&endDate={report_date_str}',
                api_key,
            )
            if daily_err is None and raw_daily is not None:
                daily_data = _sanitize_daily_stats(raw_daily, report_date_str)
                if daily_data is not None:
                    _safe_cache_set(daily_key, daily_data, STATS_CACHE_TTL_SECONDS)

        synced_iso = timezone.now().isoformat()

        if force_refresh:
            _safe_cache_set(CACHE_KEY_REFRESH_COOLDOWN, '1', REFRESH_COOLDOWN_SECONDS)

        # Case 1: Both account and transactional stats succeeded
        if account_data is not None and agg_data is not None:
            _safe_cache_delete(CACHE_KEY_LAST_FAILURE)
            _safe_cache_delete(CACHE_KEY_ACCOUNT_BACKOFF)
            snap = _base_response(
                status='connected',
                status_label='Connected',
                notice='Synced directly from Brevo read-only API.',
                report_date_str=report_date_str,
                daily_limit=daily_limit,
                soft_limit=soft_limit,
                last_synced_at=synced_iso,
                is_stale=False,
                account=account_data,
                stats=agg_data,
                daily_stats=daily_data,
                cooldown_active=force_refresh,
            )
            _safe_cache_set(CACHE_KEY_LAST_SNAPSHOT, snap, SNAPSHOT_CACHE_TTL_SECONDS)
            return snap

        # Case 2: Partial access (stats OK, account denied/unavailable e.g. 403)
        if agg_data is not None and account_data is None:
            _safe_cache_delete(CACHE_KEY_LAST_FAILURE)
            msg = (
                'Account access denied (403). Transactional reports remain available; credits are unavailable.'
                if account_err == 'forbidden'
                else 'Account endpoint unavailable. Transactional reports remain available; credits are unavailable.'
            )
            _safe_cache_set(CACHE_KEY_ACCOUNT_BACKOFF, {'notice': msg}, REFRESH_COOLDOWN_SECONDS)
            snap = _base_response(
                status='partial',
                status_label='Partial access',
                notice=msg,
                report_date_str=report_date_str,
                daily_limit=daily_limit,
                soft_limit=soft_limit,
                last_synced_at=synced_iso,
                is_stale=False,
                account=None,
                stats=agg_data,
                daily_stats=daily_data,
                cooldown_active=force_refresh,
            )
            _safe_cache_set(CACHE_KEY_LAST_SNAPSHOT, snap, SNAPSHOT_CACHE_TTL_SECONDS)
            return snap

        # Case 3: Rate limited (429) or provider unavailable -> prefer stale snapshot & cache short failure backoff
        is_rate_limited = (agg_err == 'rate_limited' or account_err == 'rate_limited')
        last_snap = _safe_cache_get(CACHE_KEY_LAST_SNAPSHOT)
        if last_snap:
            resp = dict(last_snap)
            resp['status'] = 'rate_limited' if is_rate_limited else 'cached'
            resp['status_label'] = 'Rate limited (cached)' if is_rate_limited else 'Cached · stale'
            resp['is_stale'] = True
            resp['cooldown_active'] = force_refresh
            resp['notice'] = (
                'Brevo API rate limit reached (429). Showing the last saved snapshot.'
                if is_rate_limited
                else 'Brevo is temporarily unavailable. Showing the last saved snapshot.'
            )
            _safe_cache_set(CACHE_KEY_LAST_FAILURE, resp, REFRESH_COOLDOWN_SECONDS)
            return resp

        if is_rate_limited:
            fail_resp = _base_response(
                status='rate_limited',
                status_label='Rate limited',
                notice='Brevo API rate limit reached (429) and no cached snapshot is available.',
                report_date_str=report_date_str,
                daily_limit=daily_limit,
                soft_limit=soft_limit,
                cooldown_active=force_refresh,
            )
            _safe_cache_set(CACHE_KEY_LAST_FAILURE, fail_resp, REFRESH_COOLDOWN_SECONDS)
            return fail_resp

        err_notice = (
            'Brevo API authentication failed (401). Verify BREVO_API_KEY configuration.'
            if (agg_err == 'unauthorized' or account_err == 'unauthorized')
            else 'Brevo API is currently unavailable. AetherSpace local monitoring remains accessible.'
        )
        fail_resp = _base_response(
            status='unavailable',
            status_label='Unavailable',
            notice=err_notice,
            report_date_str=report_date_str,
            daily_limit=daily_limit,
            soft_limit=soft_limit,
            cooldown_active=force_refresh,
        )
        _safe_cache_set(CACHE_KEY_LAST_FAILURE, fail_resp, REFRESH_COOLDOWN_SECONDS)
        return fail_resp
    finally:
        if got_lock:
            _safe_cache_delete(CACHE_KEY_REFRESH_LOCK)


def parse_synced_timestamp(iso_str):
    """Parse ISO sync timestamp for Django template date formatting."""
    if not iso_str:
        return None
    try:
        return datetime.fromisoformat(iso_str)
    except Exception:
        return None
