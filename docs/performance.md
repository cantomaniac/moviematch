# Performance notes

Measured on the dev Docker stack (Windows 11, Docker Desktop, `runserver`),
with the real imported catalog of about 4,240 movies. Times are medians of 7
HTTP requests with a real JWT; query counts are server-side and include the
one query that loads the JWT user. Targets are p95 from the spec (§3.1), so
there is headroom: this is a dev server, not gunicorn behind a proxy.

## Decks

`deck:{id}` in Redis holds a deck's order and reasons for 2 hours.
`POST /decks/` builds the deck once and stores it; `GET /cards/` then loads
only the movies on the page it returns.

| Request | Before caching | After caching | Target |
|---|---|---|---|
| `GET /decks/{id}/cards/?limit=10` | 215–228 ms, 11 queries | **66–67 ms, 6 queries** | — |
| `POST /decks/` (builds the whole deck) | 212–250 ms, 6–7 queries | unchanged | < 300 ms |

- "Before" is the same request with the deck's cache entry deleted, which
  runs the old path: the candidate query, re-ranking and reasons. It's also
  what happens when a deck is more than 2 hours old; it's rebuilt in the
  same order (its shuffle is seeded from its ID) and cached again.
- Cached, a page costs the same 6 queries for 1, 10 or 30 cards (the deck,
  its swiped movies, the movies, their genres, their streams, plus the JWT
  user). Tests pin these counts.
- The user's country and services are saved on the deck too, so a page
  doesn't look them up, and changing them doesn't change the deck.
- `POST /decks/` also reads the user's taste profile: one more
  query (7–8), and still 213 ms. The weights are saved on the deck, so
  rebuilding it needs no extra query and gives the same order.

## Swipes

| Request | Median | Queries | Target |
|---|---|---|---|
| `POST /swipes/`, a first like (also saves to the watchlist) | 34 ms | 12 (6 are savepoints) | < 100 ms |
| `POST /swipes/`, changing a like to a skip | 30 ms | 7 (2 are savepoints) | < 100 ms |

Sending a `deck_id` adds one query, to check that the deck is yours.

Reading cards now costs one more query: the deck's swiped movies, so they
drop out of the page (`GET /cards/` cached: 6 including the JWT user).

## Candidate query

The SQL step that picks the top 300 movies for a deck, before re-ranking.

| Answers | Median | Target |
|---|---|---|
| cozy | 119 ms | < 150 ms |
| epic | 116 ms | < 150 ms |
| dark, 1980s and 90s | 89 ms | < 150 ms |
| thrilling, 2000–2015, up to 2 h, my services | 105 ms | < 150 ms |

It runs as two queries: a narrow one that scores and ranks using only IDs and
numbers, then a load of the 300 winners by primary key. As one query it
carried every movie column through the `GROUP BY` and took 170 ms for cozy.

## POST /decks/ validation

`full_clean()` checked each of the model's 4 database constraints with its own
`SELECT` before inserting: 20 queries per new deck. The serializer has already
validated the answers and Postgres enforces the same constraints on insert, so
the service runs only the field checks. That saved 15 queries per deck.
