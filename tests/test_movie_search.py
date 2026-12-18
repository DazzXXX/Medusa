"""Movie queries against mocked Newznab/Torznab endpoints using real provider sessions."""

from urllib.parse import parse_qs, urlparse

from medusa.common import Quality
from medusa.movies import search
from medusa.movies.models import Movie, MovieMetadata, QualityProfile
from medusa.movies.releases import ACCEPTED, REJECTED, REVIEW
from medusa.providers.generic_provider import GenericProvider
from medusa.providers.nzb.newznab import NewznabProvider
from medusa.providers.torrent.torznab.torznab import TorznabProvider

import pytest


NZB_URL = 'https://indexer.test/'
TORZNAB_URL = 'https://jackett.test/api/v2.0/indexers/all/results/torznab/'
FIGHT_CLUB = Movie(
    id='m1',
    metadata=MovieMetadata(tmdb_id=550, title='Fight Club', year=1999, imdb_id='tt0137523'),
    quality=QualityProfile(allowed=(Quality.HDBLURAY, Quality.FULLHDBLURAY)),
)


def caps(movie='q,imdbid,tmdbid', general=True, movie_categories=True):
    movie_search = '<movie-search available="yes" supportedParams="{0}"/>'.format(movie) if movie else '<movie-search available="no"/>'
    categories = ('<category id="2000" name="Movies"><subcat id="2040" name="HD"/></category>'
                  '<category id="2030" name="Movies/SD"/>') if movie_categories else ''
    return ('<?xml version="1.0"?><caps><searching><search available="{0}" supportedParams="q"/>'
            '<tv-search available="yes" supportedParams="q,season,ep"/>{1}</searching>'
            '<categories>{2}<category id="5000" name="TV"/></categories></caps>').format('yes' if general else 'no', movie_search, categories)


def item(title, guid='https://indexer.test/details/1', link='https://indexer.test/getnzb/1.nzb?apikey=secret-key', namespace='newznab', **attrs):
    """Render an RSS item; extended attributes use ``newznab:attr`` or, for Torznab, ``torznab:attr``."""
    attrs.setdefault('size', '8000000000')
    rendered = ''.join('<{0}:attr name="{1}" value="{2}"/>'.format(namespace, key, value) for key, value in attrs.items())
    return ('<item><title>{0}</title><guid isPermaLink="true">{1}</guid><link>{2}</link>'
            '<pubDate>Sat, 01 Jun 2024 10:00:00 +0000</pubDate><enclosure url="{2}" length="1" type="application/x-nzb"/>'
            '{3}</item>').format(title, guid, link.replace('&', '&amp;'), rendered)


def feed(*items):
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/"'
            ' xmlns:torznab="http://torznab.com/schemas/2015/feed">'
            '<channel>{0}</channel></rss>').format(''.join(items))


def queries(requests_mock):
    return [{key: value[0] for key, value in parse_qs(urlparse(request.url).query).items()} for request in requests_mock.request_history]


@pytest.fixture
def newznab():
    provider = NewznabProvider('Test Indexer', url=NZB_URL, api_key='secret-key', cat_ids=['5030', '5040'])
    provider.enabled = True
    return provider


@pytest.fixture
def torznab():
    provider = TorznabProvider('Test Jackett', url=TORZNAB_URL, api_key='jackett-key')
    provider.enabled = True
    return provider


def api_responses(requests_mock, url, *responses):
    requests_mock.get(url + 'api', [{'text': text} for text in responses])


def test_imdb_movie_query_uses_movie_categories_and_parses_evidence(newznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(), feed(
        item('Fight.Club.1999.1080p.BluRay.x264-GRP', imdb='0137523', guid='https://indexer.test/details/abc?apikey=secret-key'),
        item('Fight.Club.1999.720p.BluRay.x264-GRP', guid='', link='https://indexer.test/getnzb/2.nzb?apikey=secret-key&i=7'),
    ))

    candidates, report = search.search_provider(newznab, FIGHT_CLUB)

    assert report.status == search.OK
    assert queries(requests_mock) == [
        {'t': 'caps', 'apikey': 'secret-key'},
        {'t': 'movie', 'cat': '2000,2030', 'imdbid': '0137523', 'apikey': 'secret-key'},
    ]
    best = candidates[0]
    assert (best.protocol, best.imdb_id, best.size, best.decision.status) == ('nzb', 'tt0137523', 8000000000, ACCEPTED)
    assert best.release_id == 'https://indexer.test/details/abc?apikey='
    assert candidates[1].release_id == 'https://indexer.test/getnzb/2.nzb?apikey=&i='
    assert 'secret-key' not in report.query
    assert newznab.cat_ids == ['5030', '5040']


def test_empty_id_query_falls_back_to_title(newznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(), feed(), feed(item('Fight.Club.1999.1080p.BluRay.x264-GRP')))

    candidates, report = search.search_provider(newznab, FIGHT_CLUB)

    assert [query.get('imdbid') or query.get('q') for query in queries(requests_mock)[1:]] == ['0137523', 'Fight Club']
    assert report.query.startswith('t=movie') and 'q=Fight Club' in report.query
    assert candidates[0].decision.status == ACCEPTED


def test_tmdb_query_when_movie_has_no_imdb_id(torznab, requests_mock):
    """Query by TMDB ID, a Jackett/Prowlarr extension used only when caps advertises it."""
    movie = Movie(id='m2', metadata=MovieMetadata(tmdb_id=550, title='Fight Club', year=1999), quality=FIGHT_CLUB.quality)
    api_responses(requests_mock, TORZNAB_URL, caps(movie='q,tmdbid'), feed(item(
        'Fight.Club.1999.1080p.BluRay.x264-GRP', link='magnet:?xt=urn:btih:abc', namespace='torznab', tmdbid='550', seeders='12', peers='15')))

    candidates, report = search.search_provider(torznab, movie)

    assert queries(requests_mock)[1] == {'t': 'movie', 'cat': '2000,2030', 'tmdbid': '550', 'apikey': 'jackett-key'}
    assert (candidates[0].protocol, candidates[0].seeders, candidates[0].leechers, candidates[0].tmdb_id) == ('torrent', 12, 3, 550)


def test_general_search_fallback_rejects_tv_and_other_films(newznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(movie=None, movie_categories=False), feed(
        item('Fight.Club.S01E01.1080p.WEB.h264-GRP'),
        item('Fight.Club.1999.1080p.BluRay.x264-GRP'),
        item('Fight.Club.2025.1080p.BluRay.x264-GRP'),
        item('Fight.Club.1080p.BluRay.x264-GRP'),
    ))

    candidates, _ = search.search_provider(newznab, FIGHT_CLUB)

    assert queries(requests_mock)[1] == {'t': 'search', 'cat': '2000', 'q': 'Fight Club 1999', 'apikey': 'secret-key'}
    statuses = {candidate.title: candidate.decision.status for candidate in candidates}
    assert statuses == {
        'Fight.Club.S01E01.1080p.WEB.h264-GRP': REJECTED,
        'Fight.Club.1999.1080p.BluRay.x264-GRP': ACCEPTED,
        'Fight.Club.2025.1080p.BluRay.x264-GRP': REJECTED,
        'Fight.Club.1080p.BluRay.x264-GRP': REVIEW,
    }


def test_wrong_indexer_id_is_rejected(newznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(), feed(item('Fight.Club.1999.1080p.BluRay.x264-GRP', imdb='9999999')))

    candidates, _ = search.search_provider(newznab, FIGHT_CLUB)

    assert [reason.code for reason in candidates[0].decision.reasons] == ['external_id_mismatch']


@pytest.mark.parametrize('responses,message', [
    ([{'text': '<?xml version="1.0"?><error code="100" description="Incorrect user credentials"/>'}], 'Provider error: Incorrect user credentials'),
    ([{'status_code': 503, 'text': 'down'}], 'Provider returned HTTP 503'),
    ([{'text': '<html>login</html>'}], 'Provider capabilities could not be parsed'),
    ([{'text': caps()}, {'status_code': 500, 'text': ''}], 'Provider returned HTTP 500'),
])
def test_provider_failures_are_reported_not_raised(newznab, requests_mock, responses, message):
    requests_mock.get(NZB_URL + 'api', responses)

    candidates, report = search.search_provider(newznab, FIGHT_CLUB)

    assert (candidates, report.status, report.message) == ([], search.ERROR, message)
    assert 'secret-key' not in report.message


def test_unsupported_providers_are_reported(newznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(movie=None, general=False))
    candidates, report = search.search_provider(newznab, FIGHT_CLUB)
    assert (candidates, report.status) == ([], search.UNSUPPORTED)

    builtin = GenericProvider('Some Tracker')
    builtin.provider_sub_type = None
    candidates, report = search.search_provider(builtin, FIGHT_CLUB)
    assert (candidates, report.status, report.provider_name) == ([], search.UNSUPPORTED, 'Some Tracker')
    assert len(requests_mock.request_history) == 1


def test_search_movie_ranks_across_providers(newznab, torznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(), feed(
        item('Fight.Club.1999.720p.BluRay.x264-GRP'), item('Fight.Club.2025.1080p.BluRay.x264-GRP')))
    api_responses(requests_mock, TORZNAB_URL, caps(), feed(item('Fight.Club.1999.1080p.BluRay.x264-GRP', link='magnet:?xt=urn:btih:abc', namespace='torznab')))

    candidates, reports = search.search_movie(FIGHT_CLUB, providers=[newznab, torznab])

    assert [candidate.title for candidate in candidates] == [
        'Fight.Club.1999.1080p.BluRay.x264-GRP', 'Fight.Club.1999.720p.BluRay.x264-GRP', 'Fight.Club.2025.1080p.BluRay.x264-GRP']
    assert [(report.provider_name, report.status) for report in reports] == [('Test Indexer', 'ok'), ('Test Jackett', 'ok')]


@pytest.mark.parametrize('url,expected', [
    ('https://x.test/get?id=1&apikey=abc&r=def', 'https://x.test/get?id=1&apikey=&r='),
    ('https://x.test/dl/1?passkey=abc', 'https://x.test/dl/1?passkey='),
    ('magnet:?xt=urn:btih:abc', 'magnet:?xt=urn:btih:abc'),
])
def test_redact_url(url, expected):
    assert search.redact_url(url) == expected


def test_link_only_items_and_unusable_items(newznab, requests_mock):
    api_responses(requests_mock, NZB_URL, caps(), feed(
        '<item><title>Fight.Club.1999.1080p.BluRay.x264-GRP</title><link>https://indexer.test/getnzb/9.nzb?apikey=secret-key</link></item>',
        '<item><title>No.Link.1999.1080p.BluRay</title><link></link><guid>x</guid></item>',
        '<item><link>https://indexer.test/getnzb/untitled.nzb</link></item>',
    ))

    candidates, report = search.search_provider(newznab, FIGHT_CLUB)

    assert report.status == search.OK
    assert [(candidate.title, candidate.download_url) for candidate in candidates] == [
        ('Fight.Club.1999.1080p.BluRay.x264-GRP', 'https://indexer.test/getnzb/9.nzb?apikey=secret-key')]


def test_parse_failure_is_isolated_to_one_provider(newznab, torznab, requests_mock, monkeypatch):
    api_responses(requests_mock, NZB_URL, caps(), feed(item('Fight.Club.1999.1080p.BluRay.x264-GRP')))
    api_responses(requests_mock, TORZNAB_URL, caps(), feed(item('Fight.Club.1999.1080p.BluRay.x264-GRP', link='magnet:?xt=urn:btih:abc', namespace='torznab')))
    real_parse = search.parse_results
    calls = []

    def flaky(text):
        calls.append(text)
        if len(calls) == 1:
            raise AttributeError('malformed item')
        return real_parse(text)

    monkeypatch.setattr(search, 'parse_results', flaky)
    candidates, reports = search.search_movie(FIGHT_CLUB, providers=[newznab, torznab])

    assert [(report.status, report.message) for report in reports] == [
        (search.ERROR, 'Provider response could not be parsed'), (search.OK, '1 results')]
    assert [candidate.provider_name for candidate in candidates] == ['Test Jackett']


def test_torznab_imdb_attribute_and_seeders(torznab, requests_mock):
    """Torznab 1.3 result attributes: imdb, seeders and peers in the torznab namespace."""
    api_responses(requests_mock, TORZNAB_URL, caps(movie='q,imdbid'), feed(item(
        'Fight.Club.1999.1080p.BluRay.x264-GRP', link='magnet:?xt=urn:btih:abc', namespace='torznab',
        imdb='0137523', seeders='7', peers='9')))

    candidates, _ = search.search_provider(torznab, FIGHT_CLUB)

    assert queries(requests_mock)[1] == {'t': 'movie', 'cat': '2000,2030', 'imdbid': '0137523', 'apikey': 'jackett-key'}
    assert (candidates[0].imdb_id, candidates[0].seeders, candidates[0].leechers, candidates[0].decision.status) == (
        'tt0137523', 7, 2, ACCEPTED)


def test_movie_search_without_supported_params_uses_standard_imdbid(newznab, requests_mock):
    """Newznab's caps example lists <movie-search> without supportedParams; t=movie accepts imdbid."""
    bare_caps = caps().replace('<movie-search available="yes" supportedParams="q,imdbid,tmdbid"/>', '<movie-search available="yes"/>')
    api_responses(requests_mock, NZB_URL, bare_caps, feed(item('Fight.Club.1999.1080p.BluRay.x264-GRP')))

    search.search_provider(newznab, FIGHT_CLUB)

    assert queries(requests_mock)[1]['imdbid'] == '0137523'


def test_no_enabled_providers(monkeypatch, app_config):
    """Zero providers: no requests, no results, no reports."""
    for name in ('providerList', 'newznabProviderList', 'torrentRssProviderList', 'torznab_providers_list'):
        app_config(name, [])

    assert search.search_movie(FIGHT_CLUB) == ([], [])
