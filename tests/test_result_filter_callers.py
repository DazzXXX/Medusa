# coding=utf-8
"""Callers of the built-in unwanted-release filters: daily search cache, manual search and post-processing."""
from __future__ import unicode_literals

import json
import sqlite3
import threading
from types import SimpleNamespace

from medusa import db
from medusa.common import HD1080p, Quality
from medusa.search import manual
from medusa.show import naming
from medusa.tv.cache import Cache

from mock.mock import Mock

import pytest

VALID = 'Show.Name.S03E04.1080p.HDTV.h264-RlsGrp'
UNWANTED = [
    'Show.Name.S03E04.1080p.HDTV.h264-RlsGrp.sample',
    'Show.Name.S03E04.SUBFIX.1080p.HDTV.h264-RlsGrp',
    'Show.Name.S03E04.DVDEXTRAS.1080p.HDTV.h264-RlsGrp',
]


@pytest.fixture
def episode(create_tvshow, create_tvepisode, app_config):
    app_config('IGNORE_WORDS', [])
    app_config('REQUIRE_WORDS', [])
    app_config('PREFERRED_WORDS', [])
    app_config('UNDESIRED_WORDS', [])
    series = create_tvshow(quality=HD1080p)
    series.want_episode = Mock(return_value=True)
    return create_tvepisode(series, 3, 4)


def test_daily_search_cache_skips_unwanted_releases(monkeypatch, episode, search_provider, create_search_result):
    """find_needed_episodes keeps only the valid cached release; the DB read is the mocked boundary."""
    provider = search_provider()
    cache = Cache(provider)
    results = [create_search_result(provider=provider, series=episode.series, episode=episode, episodes=[episode],
                                    name=name, quality=Quality.FULLHDTV) for name in [VALID] + UNWANTED]
    monkeypatch.setattr(cache, 'find_episodes', lambda episodes: {4: results})

    needed = cache.find_needed_episodes([episode])

    assert [result.name for result in needed[4]] == [VALID]


@pytest.fixture
def cache_db(monkeypatch, tmp_path):
    """A real SQLite provider cache table read by the production manual-search query."""
    filename = str(tmp_path / 'cache.db')
    database = object.__new__(db.DBConnection)
    database.filename = filename
    database.row_type = 'dict'
    database.connection = sqlite3.connect(filename)
    monkeypatch.setitem(db.db_locks, filename, threading.Lock())
    monkeypatch.setattr(manual, 'db', SimpleNamespace(DBConnection=lambda *args, **kwargs: database))
    yield database
    database.connection.close()


def test_manual_search_marks_unwanted_releases_ignored(monkeypatch, episode, search_provider, cache_db):
    provider = search_provider(provider_type='torrent')
    cache_db.action(
        'CREATE TABLE [{0}] (identifier TEXT UNIQUE, name TEXT, season NUMERIC, episodes TEXT, indexer NUMERIC, '
        'indexerid NUMERIC, url TEXT, time NUMERIC, quality NUMERIC, release_group TEXT, date_added NUMERIC, '
        'version NUMERIC, seeders NUMERIC, leechers NUMERIC, size NUMERIC, pubdate NUMERIC, proper_tags TEXT)'.format(provider.get_id()))
    series = episode.series
    for index, name in enumerate([VALID] + UNWANTED):
        cache_db.action(
            'INSERT INTO [{0}] VALUES (?, ?, 3, ?, ?, ?, ?, 100, ?, ?, NULL, -1, 10, 5, 1000, NULL, ?)'.format(provider.get_id()),
            [str(index), name, '|4|', series.indexer, series.series_id, 'https://example.invalid/{0}'.format(index),
             Quality.FULLHDTV, 'RlsGrp', ''])
    monkeypatch.setattr(manual, 'enabled_providers', lambda mode: [provider])

    results = manual.get_provider_cache_results(series, show_all_results=0, perform_search=0, season=3, episode=4)

    highlights = {item['name']: item['name_highlight'] for item in results['found_items']}
    assert highlights == dict([(VALID, '')] + [(name, 'ignored') for name in UNWANTED])
    assert json.loads(results['last_prov_updates']) == {provider.get_id(): 100}


@pytest.mark.parametrize('folder,nfo,expected', [
    pytest.param(VALID, None, VALID, id='valid-folder'),
    pytest.param('Show.Name.S03.Extras', None, None, id='extras-folder-not-a-release-name'),
    pytest.param(VALID, 'Show.Name.S03E04.720p.WEB.h264-Other.sample.nfo', VALID, id='sample-nfo-falls-back-to-folder'),
    pytest.param('Show.Name.S03E04.Samples.Of.Life', None, 'Show.Name.S03E04.Samples.Of.Life', id='word-containing-sample'),
])
def test_post_processing_release_name_skips_unwanted_names(tmp_path, folder, nfo, expected):
    """determine_release_name must not take a sample/extras name as the release name."""
    directory = tmp_path / folder
    directory.mkdir()
    (directory / 'video.mkv').write_bytes(b'media')
    if nfo:
        (directory / nfo).write_bytes(b'info')

    assert naming.determine_release_name(str(directory)) == expected
    assert sorted(path.name for path in directory.iterdir()) == sorted(['video.mkv'] + ([nfo] if nfo else []))
