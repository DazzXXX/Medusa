"""Movie release parsing and matching; ambiguous identity is never accepted automatically."""

from medusa.common import Quality
from medusa.movies.models import Movie, MovieMetadata, QualityProfile
from medusa.movies.releases import ACCEPTED, REJECTED, REVIEW, evaluate_release, normalize_imdb_id, parse_release

import pytest


ALL_HD = QualityProfile(allowed=(Quality.HDTV, Quality.HDWEBDL, Quality.HDBLURAY, Quality.FULLHDWEBDL,
                                 Quality.FULLHDBLURAY, Quality.UHD_4K_WEBDL, Quality.UHD_4K_BLURAY))


def movie(title, year, tmdb_id=1, imdb_id=None, original_title='', aliases=(), quality=ALL_HD, movie_id='m1'):
    metadata = MovieMetadata(tmdb_id=tmdb_id, title=title, year=year, imdb_id=imdb_id,
                             original_title=original_title, aliases=aliases)
    return Movie(id=movie_id, metadata=metadata, quality=quality)


def decide(target, name, **kwargs):
    return evaluate_release(target, parse_release(name), **kwargs)


def codes(decision):
    return [reason.code for reason in decision.reasons]


@pytest.fixture(autouse=True)
def words(app_config):
    """Neutral word lists so each test states the filters it relies on."""
    app_config('IGNORE_WORDS', [])
    app_config('REQUIRE_WORDS', [])
    app_config('PREFERRED_WORDS', [])


@pytest.mark.parametrize('target,name', [
    (movie('The Thing', 1982), 'The.Thing.1982.1080p.BluRay.x264-AMIABLE'),
    (movie('Dune: Part Two', 2024), 'Dune.Part.Two.2024.2160p.UHD.BluRay.x265-GROUP'),
    (movie('Kill Bill: Vol. 1', 2003), 'Kill.Bill.Vol.1.2003.1080p.BluRay.x264'),
    (movie('Blade Runner 2049', 2017), 'Blade.Runner.2049.2017.1080p.WEB-DL.DD5.1.H264-FGT'),
    (movie('1917', 2019), '1917.2019.720p.BluRay.x264-SPARKS'),
    (movie('2012', 2009), '2012.2009.1080p.BluRay.x264'),
    (movie('Mr. & Mrs. Smith', 2005), 'Mr.and.Mrs.Smith.2005.720p.BluRay.x264'),
    (movie('Spider-Man: Across the Spider-Verse', 2023), 'Spider-Man.Across.the.Spider-Verse.2023.1080p.WEB-DL'),
    (movie('Rocky II', 1979), 'Rocky.2.1979.1080p.BluRay.x264'),
    (movie('Amélie', 2001, original_title="Le Fabuleux Destin d'Amélie Poulain"),
     'Le.Fabuleux.Destin.d.Amelie.Poulain.2001.1080p.BluRay.x264'),
    (movie('Léon: The Professional', 1994, aliases=('Leon',)), 'Leon.1994.720p.BluRay.x264'),
])
def test_matching_titles_punctuation_numbers_and_alternate_titles_are_accepted(target, name):
    decision = decide(target, name)
    assert decision.status == ACCEPTED, decision.reasons
    assert decision.quality_rank > 0


@pytest.mark.parametrize('target,name,code', [
    (movie('The Thing', 2011), 'The.Thing.1982.1080p.BluRay.x264-AMIABLE', 'year_mismatch'),
    (movie('Dune', 2021), 'Dune.Part.Two.2024.2160p.UHD.BluRay.x265-GROUP', 'title_mismatch'),
    (movie('Dune: Part Two', 2024), 'Dune.2021.2160p.UHD.BluRay.x265-GROUP', 'title_mismatch'),
    (movie('Blade Runner', 1982), 'Blade.Runner.2049.2017.1080p.WEB-DL', 'title_mismatch'),
    (movie('Kill Bill: Vol. 1', 2003), 'Kill.Bill.Vol.2.2004.1080p.BluRay.x264', 'title_mismatch'),
])
def test_remakes_sequels_and_other_parts_are_rejected(target, name, code):
    decision = decide(target, name)
    assert decision.status == REJECTED
    assert code in codes(decision)


@pytest.mark.parametrize('target,name,code', [
    (movie('Fight Club', 1999), 'Fight.Club.1080p.BluRay.x264', 'release_year_missing'),
    (movie('Fight Club', None), 'Fight.Club.1999.1080p.BluRay.x264', 'movie_year_unknown'),
    (movie('Fight Club', 1999), 'Fight.Club.2000.1080p.BluRay.x264', 'year_near_match'),
])
def test_unknown_or_near_years_need_review(target, name, code):
    decision = decide(target, name)
    assert decision.status == REVIEW
    assert codes(decision) == [code]


@pytest.mark.parametrize('name', [
    'Fight.Club.S01E01.1080p.WEB.h264',
    'Fight.Club.S01.1080p.WEB.h264',
    'Fight.Club.1x02.720p.HDTV',
    'Fight.Club.1999.Season.1.1080p.WEB',
])
def test_tv_results_mixed_into_movie_feeds_are_rejected(name):
    decision = decide(movie('Fight Club', 1999), name)
    assert decision.status == REJECTED
    assert 'tv_release' in codes(decision)


def test_matching_external_id_confirms_identity_despite_title_differences():
    target = movie('Fight Club', 1999, tmdb_id=550, imdb_id='tt0137523')
    assert decide(target, 'Fight.Club.1080p.BluRay.x264', imdb_id='tt0137523').status == ACCEPTED
    assert decide(target, 'El.Club.de.la.Pelea.1080p.BluRay.x264', tmdb_id=550).status == ACCEPTED


def test_incorrect_external_ids_reject_even_a_perfect_title_match():
    target = movie('Fight Club', 1999, tmdb_id=550, imdb_id='tt0137523')
    for kwargs in ({'imdb_id': 'tt9999999'}, {'tmdb_id': 551}):
        decision = decide(target, 'Fight.Club.1999.1080p.BluRay.x264', **kwargs)
        assert decision.status == REJECTED
        assert codes(decision) == ['external_id_mismatch']


def test_same_title_and_year_in_library_is_ambiguous():
    first = movie('Crash', 2004, tmdb_id=1, movie_id='a')
    other = movie('Crash', 2004, tmdb_id=2, movie_id='b')
    decision = decide(first, 'Crash.2004.1080p.BluRay.x264', others=(first, other))
    assert decision.status == REVIEW
    assert codes(decision) == ['ambiguous_title']
    assert decide(first, 'Crash.2004.1080p.BluRay.x264', imdb_id=None, tmdb_id=1, others=(first, other)).status == ACCEPTED


def test_quality_policy_ranks_and_rejects():
    target = movie('Fight Club', 1999, quality=QualityProfile(allowed=(Quality.HDBLURAY, Quality.FULLHDBLURAY)))
    low = decide(target, 'Fight.Club.1999.720p.BluRay.x264')
    high = decide(target, 'Fight.Club.1999.1080p.BluRay.x264')
    assert high.sort_key < low.sort_key
    assert decide(target, 'Fight.Club.1999.2160p.UHD.BluRay.x265').status == REJECTED
    assert codes(decide(target, 'Fight.Club.1999.x264-GROUP')) == ['quality_unknown']
    assert codes(decide(movie('Fight Club', 1999, quality=QualityProfile()), 'Fight.Club.1999.1080p.BluRay')) == ['quality_profile_unset']


def test_ignored_required_and_preferred_words(app_config):
    target = movie('Fight Club', 1999)
    app_config('IGNORE_WORDS', ['german'])
    assert 'ignored_word' in codes(decide(target, 'Fight.Club.1999.German.1080p.BluRay.x264'))
    app_config('REQUIRE_WORDS', ['proper'])
    assert 'required_word_missing' in codes(decide(target, 'Fight.Club.1999.1080p.BluRay.x264'))
    app_config('REQUIRE_WORDS', [])
    app_config('PREFERRED_WORDS', ['remux'])
    assert decide(target, 'Fight.Club.1999.1080p.BluRay.REMUX').preferred_words == ('remux',)
    assert 'unwanted_release' in codes(decide(target, 'Fight.Club.1999.1080p.BluRay.x264.sample'))


def test_movie_parsing_leaves_episode_parser_defaults_alone():
    from medusa.name_parser.guessit_parser import guessit
    assert guessit('Fight.Club.S01E01.1080p.WEB.h264', cached=False)['type'] == 'episode'
    parse_release('Fight.Club.1999.1080p.BluRay.x264')
    assert guessit('Fight.Club.S01E01.1080p.WEB.h264', cached=False)['type'] == 'episode'


@pytest.mark.parametrize('value,expected', [
    ('0137523', 'tt0137523'), ('tt0137523', 'tt0137523'), ('137523', 'tt0137523'), ('', None), ('0', None), ('abc', None),
])
def test_indexer_imdb_ids_are_canonicalized(value, expected):
    assert normalize_imdb_id(value) == expected


def test_guessit_failures_fall_back_to_raw_name(monkeypatch):
    from guessit.api import GuessitException
    from medusa.movies import releases

    def explode(name, options=None):
        raise GuessitException(name, options)

    monkeypatch.setattr(releases.default_api, 'guessit', explode)
    parsed = parse_release('Fight.Club.1999.1080p.BluRay.x264')
    assert (parsed.title, parsed.year, parsed.quality) == ('fight club', 1999, Quality.FULLHDBLURAY)
    assert decide(movie('Fight Club', 1999), 'Fight.Club.1999.1080p.BluRay.x264').status == ACCEPTED
