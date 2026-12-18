---
title: Django 5.2 LTS remediation record and Dependabot review
category: Implemented Security & Dependency Records
order: 2
last_reviewed: 18 Dec 2026
---

# Django 5.2 LTS remediation record

**Owner Approved & Implemented in isolated `.venv_dj52` on `staging/meet-hub-test` (18 December 2026).** `requirements.txt` was updated (`Django>=5.2.20,<6.0.0` alongside compatible minimum dependency floors) and `aetherspace/settings.py` migrated legacy `STATICFILES_STORAGE` assignments to Django's `STORAGES` dictionary while preserving existing `FileSystemStorage` default and conditional WhiteNoise `CompressedManifestStaticFilesStorage` behavior. No database migrations were applied, no production data was touched, no commit/push/deploy occurred, and default-branch (`main`) Dependabot alerts #4–#9 remain open pending approved merge and rescan.

## Why this matters

The staging working tree at `5ed0e6d` plus local edits declares `Django>=4.2.0,<5.0.0` in `requirements.txt`. The local interpreter has **4.2.29**. The deployed version has not been measured. Every version allowed by this constraint falls below the six advisory fixes. Django ended 4.2 support on 7 April 2026. Even the final 4.2.30 release is below those fixes.

[Django 5.2.20](https://docs.djangoproject.com/en/5.2/releases/5.2.20/) was released on 2 December 2026. It includes seven further security fixes, including two rated high by Django. Stopping at 5.2.19 would miss them. The 5.2 LTS series receives extended support through April 2028. Keep a named maintainer responsible for reviewing subsequent security releases and refreshing the exact pin.

## Six open alerts

A read-only query of the [repository Dependabot alerts](https://github.com/yash-14-web/AetherSpace/security/dependabot) returned six open records on 18 December. Each names the direct runtime package `Django` in the pip manifest `requirements.txt`. The table uses GitHub's severity and first patched version on the 5.2 line. The exposure assessment is based on local code and configuration. It does not establish production reachability.

| Alert and advisory | Severity | Affected range → first fix | AetherSpace assessment |
|---|---|---|---|
| [#5](https://github.com/yash-14-web/AetherSpace/security/dependabot/5) · [CVE-2026-84429](https://github.com/advisories/GHSA-76g2-x83x-73r7) | Medium | `<5.2.18` → 5.2.18 | **Prioritize.** HTTP header parsing can consume excessive CPU. The installed Django request class calls `parse_header_parameters` on Content-Type during request setup. This can precede authentication. Check normal form, JSON and multipart handling after upgrading. |
| [#4](https://github.com/yash-14-web/AetherSpace/security/dependabot/4) · [CVE-2026-77050](https://github.com/advisories/GHSA-mxcg-2f2x-4q92) | Medium | `<5.2.18` → 5.2.18 | Language selection can consume excessive memory. Internationalization is enabled, but the project uses `en-us` and no `LocaleMiddleware`, language selection route or direct use of the affected helper was found. Confirm any deployment-specific language handling. |
| [#6](https://github.com/yash-14-web/AetherSpace/security/dependabot/6) · [CVE-2026-87890](https://github.com/advisories/GHSA-7cqx-w4gp-37v7) | Medium | `<5.2.18` → 5.2.18 | Spatial lookup request forgery. No GeoDjango backend, raster field or spatial query using uploaded bytes was found. |
| [#7](https://github.com/yash-14-web/AetherSpace/security/dependabot/7) · [CVE-2026-114582](https://github.com/advisories/GHSA-c37w-4pqp-2hm7) | Medium | `<5.2.19` → 5.2.19 | Spatial reference parsing can access remote or local resources. No GeoDjango or GDAL transform path was found. If enabled elsewhere, check GDAL 3.9+ as required for full protection. |
| [#8](https://github.com/yash-14-web/AetherSpace/security/dependabot/8) · [CVE-2026-113593](https://github.com/advisories/GHSA-rpcg-ffqj-qpjw) | Low | `<5.2.19` → 5.2.19 | Missing and empty headers can share a page-cache key. No `cache_page` or Django response cache middleware was found. `core/cache_utils.py` and the Redis throttling and presence paths use explicit keys. Verify private responses and any upstream cache separately. |
| [#9](https://github.com/yash-14-web/AetherSpace/security/dependabot/9) · [CVE-2026-87975](https://github.com/advisories/GHSA-x869-hccf-fv7r) | Medium | `<5.2.18` → 5.2.18 | Model formsets with editable primary keys can violate queryset boundaries. No custom model or inline formset factory was found. `WorkspaceAdmin.list_editable` exposes a quota field, while `Workspace.id` is a non-editable UUID. Recheck admin authorization and isolation. |

The [October fixes](https://docs.djangoproject.com/en/5.2/releases/5.2.18/) and [November fixes](https://docs.djangoproject.com/en/5.2/releases/5.2.19/) describe the affected configurations. Low apparent exposure does not justify dismissing any alert. Keep all six open pending remediation and a fresh scan.

## Compatibility evidence

| Check | Result and limits |
|---|---|
| Runtime | The checkout and Render configuration use Python 3.13.2. Django [4.2 supports through Python 3.12](https://docs.djangoproject.com/en/4.2/faq/install/), while [5.2 supports both 3.12 and 3.13](https://docs.djangoproject.com/en/5.2/releases/5.2/). Review the Python patch level independently. |
| PostgreSQL | The documented Supabase PostgreSQL 15+ and `psycopg2-binary>=2.9.9` meet the [5.2 requirements](https://docs.djangoproject.com/en/5.2/ref/databases/) of PostgreSQL 14+ and psycopg2 2.8.4+. Confirm the deployed versions separately. Retain TLS, existing pooling, RLS and storage boundaries. |
| Resolver | A Windows Python 3.13 pip dry run ignoring installed packages resolved all 19 direct requirements with only the Django constraint replaced. It selected Channels 4.3.2, Daphne 4.2.3, channels-redis 4.3.0, WhiteNoise 6.12.0, dj-database-url 3.2.0 and psycopg2-binary 2.9.13. Repeat on Render-compatible Linux. Broad minimums can change other versions on a fresh build. |
| Application | The checksum-verified [5.2.20 wheel](https://pypi.org/project/Django/5.2.20/) was loaded from a temporary directory with the existing local packages and synthetic deployment settings. ASGI initialized, `check` and `check --deploy` reported zero issues, and all 201 HTML templates compiled. URL fields emitted warnings about a future default scheme change. Review scheme-less URL validation separately. |
| Migrations | The offline graph contained 77 nodes with no conflicts or detected model differences. No migration was generated or applied. This cannot establish the live database migration state. |
| Coverage | The process excluded project `.env` values and blocked database and external service connections. Local packages included dj-database-url 3.1.2 and psycopg2-binary 2.9.12. PyJWT and Uvicorn were absent from that interpreter. Resolution succeeded for both, but the checks did not exercise JaaS signing, Redis transport, PostgreSQL, live browsers or the full regression suite. |

## Implemented changes and verification summary (`staging/meet-hub-test`)

1. **Dependency manifest (`requirements.txt`)**: Updated Django to `Django>=5.2.20,<6.0.0` and updated compatible minimum constraints (`daphne>=4.2.3`, `channels>=4.3.2`, `channels-redis>=4.3.0`, `redis>=7.0.0`, `dj-database-url>=3.1.2`, `psycopg2-binary>=2.9.12`, `whitenoise>=6.9.0`, `python-dotenv>=1.0.0`, `requests>=2.32.0`, `Pillow>=12.0.0`, `gunicorn>=23.0.0`, `uvicorn>=0.28.0`, `cryptography>=46.0.7`, `PyJWT>=2.14.0`) while preserving `markdown>=3.5.0`, `bleach>=6.0.0`, `beautifulsoup4>=4.12.0`, `html5lib>=1.1`, and `openpyxl>=3.1.2`. Pre-upgrade (`Django==4.2.29`, saved for rollback) and post-upgrade freezes were captured, both isolated `.venv_dj52` (`Django==5.2.20`) and the owner's global Python `3.13.2` environment (`Django==5.2.20`, `pillow==12.3.0` preserving `streamlit==1.54.0` `<13`, `PyJWT==2.15.1`, `uvicorn==0.58.0`) were verified (`pip check` 0 conflicts, `manage.py check` 0 issues), and `.venv_dj52` remains preserved.
2. **Storage configuration (`aetherspace/settings.py`)**: Replaced the two legacy `STATICFILES_STORAGE` assignments (`RemovedInDjango51Warning` / removed in Django 5.1) with Django's [storage aliases](https://docs.djangoproject.com/en/5.2/ref/settings/#storages). With `DEBUG=False`, Django 5.2 previously fell back to plain `StaticFilesStorage` without `STORAGES`. Quota governance, Supabase private storage uploads (`files/services.py`), and Bleach HTML sanitization remain unchanged. The implemented configuration is shown below:

```python
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}
```

The existing default alias preserves Django's default file API while workspace uploads continue routing through the private Supabase service. Under `.venv_dj52` (`Django==5.2.20`, `whitenoise==6.12.0`), `pip check`, `manage.py check`, `manage.py check --deploy` (with isolated synthetic deploy flags), ASGI initialization (`ProtocolTypeRouter`), `makemigrations --check --dry-run` (`No changes detected`; DB migration-history check emitted a `RuntimeWarning` due to sandbox egress block on PostgreSQL `5432`), and an isolated `collectstatic --noinput` (`146` files copied, `426` post-processed, `staticfiles.json` generated at `11597` bytes) all succeeded without modifying repository static output.

## Rollout gates, risks and rollback

1. **Completed local isolation (`staging/meet-hub-test`)**: Pre-upgrade (`Django==4.2.29`) and post-upgrade (`Django==5.2.20`) dependency sets were captured; `151/154` security/auth/core tests and `46/48` XSS/files tests passed in isolated SQLite `:memory:` runs with Postgres-only RLS `RunSQL` (`files.0003`, `meetings.0005`) bypassed in memory (`3` + `2` failures were pre-existing test-drift expectations unrelated to Django 5.2).
2. **Remaining verification & risks**: `forms.URLField` emits a benign `RemovedInDjango60Warning` regarding the future Django 6.0 `http -> https` default scheme transition (left unchanged to preserve existing validation behavior); `bleach>=6.0.0` remains unchanged per owner policy despite upstream deprecation; Linux/Render clean install, live PostgreSQL RLS migration verification, and owner manual QA across Auth, Task Hub, Bug Hub, Chat, Meet Hub, File Storage, and Docs remain pending.
3. **Before any deployment**, review the [staging runbook](../17_STAGING_AND_LAUNCH_RUNBOOK.md). The current Render build runs migrations automatically. Require explicit approval of the plan, backups and rollback point first. Keep [owner acceptance and release gates](../decisions/RELEASE_AND_VERIFICATION_POLICY.md), including multi-user verification and `DEP-GATE`, open until evidenced.
4. **Close only with evidence.** [Dependabot monitors the default branch](https://docs.github.com/en/code-security/concepts/supply-chain-security/dependabot-alerts), currently `main`. Local edits on `staging/meet-hub-test` cannot close alerts #4–#9 until approved merge, deployment, and GitHub rescan. Record exceptions and outstanding gates in the tracker and MCPT.
5. **On regression**, pause rollout and restrict exposure. Restore the last approved commit (`requirements.txt` + `aetherspace/settings.py`), dependencies, and matching static assets together. A return to Django 4.2 restores the CVE exposure. Never reverse live migrations automatically.
