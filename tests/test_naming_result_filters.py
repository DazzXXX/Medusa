# coding=utf-8
"""Tests for the built-in unwanted-release filters."""
from __future__ import unicode_literals

from medusa.show import naming

import pytest


@pytest.mark.parametrize('name,expected', [
    ('Show.S02.SAMPLE', False),
    ('Show.S02.720p.HDTV.x264-GRP.sample', False),
    ('Show.S02E01.SUBFIX.720p.HDTV', False),
    ('Show.S02E01.NFOFIX.720p.HDTV', False),
    ('Show.S02.DVDEXTRAS', False),
    ('Show.S02.Extras.720p', False),
    ('Show.S02', True),
    ('Show.S02.720p.HDTV.x264-GRP', True),
    ('Shomin.Sample.S01E01.720p', True),
    ('Show.S02E01.Samples.Of.Life.720p', True),
])
def test_filter_bad_releases(name, expected):
    assert naming.filter_bad_releases(name, parse=False) is expected


@pytest.mark.parametrize('name,words,expected', [
    ('Show.S01E01.German.720p', ['german'], 'german'),
    ('Show.S01E01.720p.x264.re.enc', ['re.enc'], 're.enc'),
    ('Show.S01E01.720p.x264.reXenc', 're.enc', False),
])
def test_user_words_are_matched_literally(name, words, expected):
    assert naming.contains_at_least_one_word(name, words) == expected
