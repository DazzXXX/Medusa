"""Manual movie release search over Newznab and Torznab providers.

Provider credentials, URLs and sessions are reused from the configured TV providers, but
movie queries, categories and capability parsing are separate: nothing here changes a
provider's TV settings or writes to the TV provider cache.
"""

import logging
import re
from dataclasses import dataclass
from typing import Optional, Tuple

from medusa import app
from medusa.bs4_parser import BS4Parser
from medusa.helper.common import convert_size, try_int
from medusa.logger.adapters.style import BraceAdapter
from medusa.movies.releases import evaluate_release, normalize_imdb_id, parse_release
from medusa.providers.generic_provider import GenericProvider
from medusa.providers.nzb.newznab import NewznabProvider

from six.moves.urllib.parse import urljoin

log = BraceAdapter(logging.getLogger(__name__))
log.logger.addHandler(logging.NullHandler())

# Newznab/Torznab standard movie category; used when caps lists no movie categories.
DEFAULT_MOVIE_CATEGORIES = ('2000',)
# Beyond the TV cache's apikey rule: other credential parameters used by indexers and trackers.
_SECRET_PARAMS_RE = re.compile(r'(?i)([?&](?:api_key|passkey|r|i)=)[^&]*')

OK = 'ok'
UNSUPPORTED = 'unsupported'
ERROR = 'error'


@dataclass(frozen=True)
class MovieCapabilities:
    """Movie-relevant capabilities of a Newznab/Torznab endpoint."""

    movie_search: Tuple[str, ...]
    search: bool
    categories: Tuple[str, ...]


@dataclass(frozen=True)
class ProviderReport:
    """Per-provider outcome, so unsupported and failing providers are visible to users."""

    provider_id: str
    provider_name: str
    status: str
    message: str = ''
    query: str = ''


@dataclass(frozen=True)
class ReleaseCandidate:
    """A provider result with its evidence and decision; ``release_id`` contains no secrets."""

    provider_id: str
    provider_name: str
    protocol: str
    release_id: str
    title: str
    size: int
    pubdate: Optional[str]
    seeders: Optional[int]
    leechers: Optional[int]
    imdb_id: Optional[str]
    tmdb_id: Optional[int]
    parsed: object
    decision: object
    download_url: str = ''


class ProviderError(Exception):
    """A provider request failed; the message never includes credentials."""


def redact_url(url):
    """Remove API keys and passkeys so a URL can be stored or shown.

    Starts from the TV cache identifier convention (``NewznabProvider.IDENTIFIER_REGEX``,
    which blanks ``apikey``) and also blanks the other credential parameters, because the
    movie release ID is returned to the web UI.
    """
    return _SECRET_PARAMS_RE.sub(r'\1', NewznabProvider.IDENTIFIER_REGEX.sub('apikey=', url or ''))


def is_movie_capable(provider):
    """Only Newznab-protocol providers expose standard movie queries."""
    return provider.provider_sub_type in (GenericProvider.NEWZNAB, GenericProvider.TORZNAB)


def _auth_params(provider):
    if provider.provider_sub_type == GenericProvider.TORZNAB:
        return {'apikey': provider.api_key} if provider.api_key else {}
    return {'apikey': provider.api_key} if provider.needs_auth and provider.api_key else {}


def _request(provider, params):
    query = dict(params)
    query.update(_auth_params(provider))
    response = provider.session.get(urljoin(provider.url, 'api'), params=query)
    if response is None:
        raise ProviderError('No response from provider')
    if not response.ok:
        raise ProviderError('Provider returned HTTP {0}'.format(response.status_code))
    text = response.text or ''
    error = re.search(r'<error\b[^>]*\bdescription="([^"]*)"', text, re.IGNORECASE)
    if error:
        raise ProviderError('Provider error: {0}'.format(error.group(1)))
    return text


def get_capabilities(provider):
    """Read ``t=caps`` for movie search parameters and movie categories."""
    text = _request(provider, {'t': 'caps'})
    with BS4Parser(text, 'html5lib') as html:
        searching = html.find('searching')
        if not searching or not html.find('categories'):
            raise ProviderError('Provider capabilities could not be parsed')

        def available(tag):
            element = searching.find(tag)
            return element if element is not None and element.get('available') == 'yes' else None

        movie = available('movie-search')
        # Newznab's caps example omits supportedParams; its t=movie always accepts q and imdbid.
        supported = (movie.get('supportedparams') or 'q,imdbid') if movie else ''
        params = tuple(param.strip().lower() for param in supported.split(',') if param.strip())
        categories = []
        for category in html('category'):
            if 'movie' in category.get('name', '').lower() and category.get('id'):
                categories.append(category['id'])
        return MovieCapabilities(movie_search=params, search=available('search') is not None, categories=tuple(categories))


def _queries(movie, caps):
    """Yield query params from most to least specific; ID queries fall back to title."""
    metadata = movie.metadata
    categories = ','.join(caps.categories or DEFAULT_MOVIE_CATEGORIES)
    if caps.movie_search:
        if metadata.imdb_id and 'imdbid' in caps.movie_search:
            yield {'t': 'movie', 'cat': categories, 'imdbid': metadata.imdb_id[2:]}
        elif 'tmdbid' in caps.movie_search:
            yield {'t': 'movie', 'cat': categories, 'tmdbid': str(metadata.tmdb_id)}
        if 'q' in caps.movie_search:
            yield {'t': 'movie', 'cat': categories, 'q': metadata.title}
    elif caps.search:
        query = metadata.title if metadata.year is None else '{0} {1}'.format(metadata.title, metadata.year)
        yield {'t': 'search', 'cat': categories, 'q': query}


def parse_results(text):
    """Parse RSS items, keeping indexer IDs and seed counts as evidence.

    The providers' own ``parse`` methods are not reused: they return only title, link,
    size and pubdate (plus seeders for Torznab) and drop the ``imdb``/``tmdbid`` attributes
    and GUID that movie identity matching needs. Item handling otherwise follows them:
    html5lib parsing, enclosure URL before ``<link>``, ``size`` attribute before ``<size>``.
    """
    items = []
    with BS4Parser(text, 'html5lib') as html:
        for item in html('item'):
            title = item.title.get_text(strip=True) if item.title else ''
            url = item.enclosure.get('url', '').strip() if item.enclosure else ''
            if not url and item.link:
                # html5lib treats <link> as a void element, leaving the URL as the next node.
                following = item.link.next
                url = item.link.get_text(strip=True) or (following.strip() if isinstance(following, str) else '')
            if not (title and url):
                continue
            attrs = {}
            for attr in item(re.compile(r'^(newznab|torznab):attr$')):
                attrs.setdefault(attr.get('name', '').lower(), attr.get('value', ''))
            guid = item.guid.get_text(strip=True) if item.guid else ''
            size = attrs.get('size') or (item.size.get_text(strip=True) if item.size else None) or (
                item.enclosure.get('length') if item.enclosure else None)
            pubdate = item.pubdate.get_text(strip=True) if item.pubdate else None
            tmdb_id = try_int(attrs.get('tmdbid') or attrs.get('tmdb'), 0)
            items.append({
                'title': title,
                'url': url,
                'release_id': redact_url(guid or url),
                'size': (convert_size(size) or -1) if size else -1,
                'pubdate': pubdate or None,
                'seeders': try_int(attrs['seeders']) if 'seeders' in attrs else None,
                'leechers': try_int(attrs['peers']) - try_int(attrs.get('seeders')) if 'peers' in attrs else None,
                'imdb_id': normalize_imdb_id(attrs.get('imdbid') or attrs.get('imdb')),
                'tmdb_id': tmdb_id if tmdb_id > 0 else None,
            })
    return items


def search_provider(provider, movie, others=()):
    """Search one provider; returns (candidates, report) and never raises provider failures."""
    report = dict(provider_id=provider.get_id(), provider_name=provider.name)
    if not is_movie_capable(provider):
        return [], ProviderReport(status=UNSUPPORTED, message='Movie search requires a Newznab or Torznab provider', **report)
    try:
        caps = get_capabilities(provider)
        queries = list(_queries(movie, caps))
        if not queries:
            return [], ProviderReport(status=UNSUPPORTED, message='Provider supports neither movie nor general search', **report)
        items, used = [], ''
        for params in queries:
            used = ', '.join('{0}={1}'.format(key, value) for key, value in params.items())
            items = parse_results(_request(provider, params))
            if items:
                break
    except ProviderError as error:
        log.warning('Movie search failed for {provider}: {error}', {'provider': provider.name, 'error': error})
        return [], ProviderReport(status=ERROR, message=str(error), **report)
    except (AttributeError, TypeError, KeyError, ValueError, IndexError):
        log.exception('Failed parsing movie search results from {provider}', {'provider': provider.name})
        return [], ProviderReport(status=ERROR, message='Provider response could not be parsed', **report)

    candidates = []
    for item in items:
        parsed = parse_release(item['title'])
        candidates.append(ReleaseCandidate(
            provider_id=report['provider_id'], provider_name=report['provider_name'], protocol=provider.provider_type,
            release_id=item['release_id'], title=item['title'], size=item['size'], pubdate=item['pubdate'],
            seeders=item['seeders'], leechers=item['leechers'], imdb_id=item['imdb_id'], tmdb_id=item['tmdb_id'],
            parsed=parsed, decision=evaluate_release(movie, parsed, item['imdb_id'], item['tmdb_id'], others),
            download_url=item['url'],
        ))
    return candidates, ProviderReport(status=OK, message='{0} results'.format(len(candidates)), query=used, **report)


def enabled_providers():
    """Every enabled provider, so unsupported ones can be reported rather than skipped silently."""
    providers = app.providerList + app.newznabProviderList + app.torrentRssProviderList + app.torznab_providers_list
    return [provider for provider in providers if provider.is_enabled()]


def search_movie(movie, providers=None, others=()):
    """Search providers for ``movie``; return ranked candidates and one report per provider."""
    candidates, reports = [], []
    for provider in enabled_providers() if providers is None else providers:
        found, report = search_provider(provider, movie, others)
        candidates.extend(found)
        reports.append(report)
    candidates.sort(key=lambda candidate: (candidate.decision.sort_key, -(candidate.seeders or 0), -candidate.size))
    return candidates, reports
