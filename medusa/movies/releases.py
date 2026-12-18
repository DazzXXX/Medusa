"""Parse movie release names and decide whether a release is the selected movie.

Title and year are evidence, never identity: same-title remakes, ambiguous names and
missing years are reported for manual review instead of being accepted silently.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Tuple

from guessit.api import GuessitException

from medusa import app
from medusa.common import Quality
from medusa.movies.models import validate_imdb_id
from medusa.name_parser.rules import default_api
from medusa.show.naming import contains_at_least_one_word, result_filters

ACCEPTED = 'accepted'
REVIEW = 'review'
REJECTED = 'rejected'
_STATUS_ORDER = {ACCEPTED: 0, REVIEW: 1, REJECTED: 2}

# Episode-numbered and season releases; checked on the raw name so movie parsing
# (which can mistake "Part Two" for an episode) is never used to classify TV.
_TV_RE = re.compile(
    r'(?:^|[\W_])(?:s\d{1,3}(?:[ ._-]?e\d{1,4})+|s\d{1,3}(?=[\W_]|$)|\d{1,2}x\d{2,3}|e\d{2,4}'
    r'|season[ ._-]?\d+|complete[ ._-]series)(?=[\W_]|$)',
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r'(?<![0-9])(?:18|19|20)[0-9]{2}(?![0-9])')
_NUMBER_WORDS = {
    'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5', 'six': '6', 'seven': '7', 'eight': '8',
    'nine': '9', 'ten': '10', 'ii': '2', 'iii': '3', 'iv': '4', 'vi': '6', 'vii': '7', 'viii': '8', 'ix': '9',
}
_IMDB_RE = re.compile(r'^(?:tt)?([0-9]+)$')


def normalize_title(value):
    """Reduce a title to comparable words: accents, case, punctuation and number spellings."""
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(char for char in value if not unicodedata.combining(char)).casefold()
    value = value.replace('&', ' and ').replace("'", '').replace('’', '')
    words = re.sub(r'[\W_]+', ' ', value).split()
    return ' '.join(_NUMBER_WORDS.get(word, word) for word in words)


def normalize_imdb_id(value):
    """Return a canonical ``tt`` IMDb ID from indexer attributes, or None when unusable."""
    match = _IMDB_RE.match(str(value or '').strip())
    if not match or not int(match.group(1)):
        return None
    return validate_imdb_id('tt' + match.group(1).zfill(7))


@dataclass(frozen=True)
class ParsedRelease:
    """Movie evidence extracted from a release name."""

    name: str
    title: str
    year: Optional[int]
    quality: int
    is_tv: bool


@dataclass(frozen=True)
class Reason:
    """Why a release needs review or was rejected; ``code`` is stable for clients."""

    code: str
    status: str
    message: str


@dataclass(frozen=True)
class Decision:
    """Outcome for one release: accepted, needs review, or rejected, with reasons."""

    status: str
    reasons: Tuple[Reason, ...]
    quality_rank: int
    preferred_words: Tuple[str, ...]

    @property
    def sort_key(self):
        """Accepted first, then higher allowed quality, then more preferred words."""
        return _STATUS_ORDER[self.status], -self.quality_rank, -len(self.preferred_words)


def parse_release(name):
    """Parse a release in movie mode without touching the episode parser's defaults or cache."""
    try:
        guess = default_api.guessit(name, options={'type': 'movie'})
    except GuessitException:
        # Fall back to the raw name: the last year-like token, with the text before it as title.
        years = _YEAR_RE.findall(name)
        guess = {'year': int(years[-1])} if years else {}
    year = guess.get('year') if isinstance(guess.get('year'), int) else None
    title = guess.get('title') if isinstance(guess.get('title'), str) else ''
    if year:
        # GuessIt files "Part Two", "Vol. 1" etc. under other properties. The text before
        # the release year keeps them, and also keeps numeric titles like "Blade Runner 2049".
        positions = [match.start() for match in _YEAR_RE.finditer(name) if int(match.group()) == year]
        prefix = name[:positions[-1]] if positions else ''
        if normalize_title(prefix):
            title = prefix
    return ParsedRelease(
        name=name,
        title=normalize_title(title),
        year=year,
        quality=Quality.name_quality(name),
        is_tv=bool(_TV_RE.search(name)),
    )


def _title_key(title):
    """Ignore word breaks too, so "d'Amelie"/"d.Amelie" and "WALL-E"/"WALL·E" compare equal."""
    return normalize_title(title).replace(' ', '')


def _titles(metadata):
    return {_title_key(title) for title in (metadata.title, metadata.original_title) + tuple(metadata.aliases) if title}


def _identity(metadata, parsed, imdb_id, tmdb_id):
    """Return (confirmed, reasons) for external IDs, title and year evidence."""
    if tmdb_id is not None and tmdb_id != metadata.tmdb_id:
        return False, [Reason('external_id_mismatch', REJECTED, 'Indexer TMDB ID {0} belongs to a different movie'.format(tmdb_id))]
    if imdb_id is not None and metadata.imdb_id and imdb_id != metadata.imdb_id:
        return False, [Reason('external_id_mismatch', REJECTED, 'Indexer IMDb ID {0} belongs to a different movie'.format(imdb_id))]
    if tmdb_id is not None or (imdb_id is not None and imdb_id == metadata.imdb_id):
        return True, []

    if _title_key(parsed.title) not in _titles(metadata):
        return False, [Reason('title_mismatch', REJECTED, 'Release title does not match the movie or its alternate titles')]
    if metadata.year is None:
        return False, [Reason('movie_year_unknown', REVIEW, 'Movie year is unknown, so remakes cannot be ruled out')]
    if parsed.year is None:
        return False, [Reason('release_year_missing', REVIEW, 'Release has no year, so remakes cannot be ruled out')]
    if parsed.year == metadata.year:
        return True, []
    if abs(parsed.year - metadata.year) == 1:
        return False, [Reason('year_near_match', REVIEW, 'Release year {0} is one year from {1}'.format(parsed.year, metadata.year))]
    return False, [Reason('year_mismatch', REJECTED, 'Release year {0} differs from {1}; likely a different film'.format(parsed.year, metadata.year))]


def evaluate_release(movie, parsed, imdb_id=None, tmdb_id=None, others=()):
    """Decide whether ``parsed`` is ``movie``, and whether its quality and words are acceptable.

    :param movie: the selected library ``Movie``
    :param parsed: ``ParsedRelease`` for the result
    :param imdb_id: canonical IMDb ID reported by the indexer, if any
    :param tmdb_id: TMDB movie ID reported by the indexer, if any
    :param others: other library ``Movie`` records; an equally good match makes the result ambiguous
    """
    metadata = movie.metadata
    reasons = []
    if parsed.is_tv:
        reasons.append(Reason('tv_release', REJECTED, 'Release is a TV episode or season'))
    else:
        confirmed, identity_reasons = _identity(metadata, parsed, imdb_id, tmdb_id)
        reasons.extend(identity_reasons)
        if confirmed and imdb_id is None and tmdb_id is None:
            for other in others:
                if other.id != movie.id and _identity(other.metadata, parsed, None, None)[0]:
                    reasons.append(Reason('ambiguous_title', REVIEW, 'Release also matches {0} ({1}) in the library'.format(
                        other.metadata.title, other.metadata.year or 'unknown year')))
                    break

    allowed = movie.quality.allowed
    rank = 0
    if parsed.quality in (Quality.UNKNOWN, Quality.NA):
        reasons.append(Reason('quality_unknown', REVIEW, 'Release quality could not be determined'))
    elif not allowed:
        reasons.append(Reason('quality_profile_unset', REVIEW, 'Movie has no allowed qualities configured'))
    elif parsed.quality not in allowed:
        reasons.append(Reason('quality_not_allowed', REJECTED, '{0} is not an allowed quality'.format(
            Quality.qualityStrings.get(parsed.quality, parsed.quality))))
    else:
        rank = allowed.index(parsed.quality) + 1

    unwanted = contains_at_least_one_word(parsed.name, result_filters)
    if unwanted:
        reasons.append(Reason('unwanted_release', REJECTED, 'Release contains unwanted content: {0}'.format(unwanted)))
    ignored = contains_at_least_one_word(parsed.name, app.IGNORE_WORDS)
    if ignored:
        reasons.append(Reason('ignored_word', REJECTED, 'Release contains ignored word: {0}'.format(ignored)))
    if app.REQUIRE_WORDS and not contains_at_least_one_word(parsed.name, app.REQUIRE_WORDS):
        reasons.append(Reason('required_word_missing', REJECTED, 'Release contains none of the required words'))
    preferred = tuple(word for word in app.PREFERRED_WORDS if contains_at_least_one_word(parsed.name, [word]))

    statuses = {reason.status for reason in reasons}
    status = REJECTED if REJECTED in statuses else REVIEW if REVIEW in statuses else ACCEPTED
    return Decision(status=status, reasons=tuple(reasons), quality_rank=rank, preferred_words=preferred)
