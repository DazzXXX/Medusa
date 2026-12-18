# Movie release search

Part of milestone [#12493](https://github.com/pymedusa/Medusa/issues/12493) of
[#3741](https://github.com/pymedusa/Medusa/issues/3741). Stacked on the
[library foundation](movie-library.md) and [API/screens](movie-library-api.md).

A movie's detail page has **Find releases**. It searches every enabled provider
once, synchronously, and lists each result with a decision and its reasons. Nothing
is downloaded; client submission is milestone #12494.

## Parsing (`medusa.movies.releases.parse_release`)

Release names are parsed by GuessIt in movie mode through Medusa's rule set, called
directly so the episode parser's options and its cache are untouched. Because
GuessIt files "Part Two" or "Vol. 1" outside the title, the title evidence is the
text before the release year when one is found (this also keeps numeric titles such
as *Blade Runner 2049* or *2012*). Titles are compared after removing accents, case,
punctuation and word breaks, mapping `&` to `and`, and spelling numbers one–ten
and roman numerals ii–ix as digits. Quality uses the existing `Quality.name_quality`.

TV releases are detected from the raw name (`S01E01`, `S01`, `1x02`, `E01`,
`Season 1`, `Complete Series`), not from movie-mode parsing.

## Decisions (`evaluate_release`)

Each result is `accepted`, `review` or `rejected`, with `reasons` (`code`, `status`,
`message`). Any rejected reason rejects; otherwise any review reason requires review.

| Code | Status | When |
| --- | --- | --- |
| `tv_release` | rejected | Episode or season release. |
| `external_id_mismatch` | rejected | Indexer IMDb/TMDB ID differs from the movie's. |
| `title_mismatch` | rejected | Title differs from the title, original title and aliases. |
| `year_mismatch` | rejected | Year differs by more than one (remakes). |
| `year_near_match` | review | Year differs by exactly one. |
| `release_year_missing` / `movie_year_unknown` | review | A remake cannot be ruled out. |
| `ambiguous_title` | review | Another library movie has the same title and year. |
| `quality_not_allowed` | rejected | Quality is not in the movie's allowed list. |
| `quality_unknown` / `quality_profile_unset` | review | Quality cannot be checked. |
| `unwanted_release` | rejected | Built-in sample/subfix/extras filters. |
| `ignored_word` / `required_word_missing` | rejected | Global ignore/require word lists. |

A matching indexer ID confirms identity regardless of title. Results sort by
decision, then position in the allowed quality list (later is better), preferred
words, seeders and size.

## Providers (`medusa.movies.search`)

Only Newznab and Torznab providers support movie queries; other enabled providers
are reported as `unsupported`. URLs, API keys and sessions come from the provider
configuration. Movie categories and capabilities are read from `t=caps` per search
and never written back, so TV categories, search modes and the provider cache are
unchanged.

1. `movie-search` with `imdbid` (or `tmdbid` when there is no IMDb ID) if supported;
   if that returns nothing, `t=movie&q=<title>` when `q` is supported.
2. Without movie search, `t=search&q=<title> <year>`.
3. Categories are the caps categories named "Movies…", else the standard `2000`.

Results are parsed by `parse_results` rather than the providers' `parse` methods,
which drop the GUID and the `imdb`/`tmdbid` attributes that identity matching needs.
Query and attribute names follow the Newznab API and Torznab 1.3 specifications:
`t=movie&imdbid=<7 digits without tt>`, result attribute `imdb` in the `newznab:attr`
or `torznab:attr` namespace, and `<movie-search>` without `supportedParams` meaning
the standard `q` and `imdbid`. `tmdbid` (query and attribute) is a Jackett/Prowlarr
extension, used only when caps advertises it.

HTTP failures, Newznab `<error>` responses and unparsable caps produce an `error`
report for that provider; the search continues with the others. Messages never
contain credentials. `releaseId` is the item GUID or link with `apikey`, `api_key`,
`passkey`, `r` and `i` values removed; the download URL is kept server-side and is
not returned by the API.

## Not done yet

- Language and source preferences beyond quality and word lists.
- Movie-specific provider options (separate categories, enable/disable for movies).
- Caching caps between searches; background or parallel provider queries.
- Sending a selected release to a download client (#12494).
