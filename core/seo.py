"""Public discovery only. Existing views still control access."""
from functools import wraps
from xml.etree import ElementTree as ET

from django.conf import settings
from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.http import require_safe

from .docs_engine import PUBLIC_DOC_SLUG_ALIASES, get_public_docs


def absolute(name, **kwargs):
    return settings.SITE_URL.rstrip('/') + reverse('core:' + name, kwargs=kwargs)


def public_page(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if request.method in ('GET', 'HEAD') and response.status_code == 200:
            name = request.resolver_match.url_name
            if name == 'docs' and request.GET.get('q', '').strip():
                response['X-Robots-Tag'] = 'noindex'
            else:
                link = f'<{absolute(name, **kwargs)}>; rel="canonical"'
                previous = response.get('Link')
                response['Link'] = f'{previous}, {link}' if previous else link
        return response
    return wrapped


@require_safe
def sitemap(request):
    urls = [absolute(name) for name in ('landing', 'about', 'contact', 'privacy', 'terms', 'docs')]
    for guide in get_public_docs():
        if PUBLIC_DOC_SLUG_ALIASES.get(guide.slug, guide.slug) == guide.slug:
            urls.append(absolute('docs_detail', slug=guide.slug))
    root = ET.Element('urlset', xmlns='http://www.sitemaps.org/schemas/sitemap/0.9')
    for url in dict.fromkeys(urls):
        ET.SubElement(ET.SubElement(root, 'url'), 'loc').text = url
    return HttpResponse(ET.tostring(root, encoding='utf-8', xml_declaration=True),
                        content_type='application/xml; charset=utf-8')


@require_safe
def robots(request):
    body = f"User-agent: *\nDisallow:\nSitemap: {absolute('sitemap')}\n"
    return HttpResponse(body, content_type='text/plain; charset=utf-8')
