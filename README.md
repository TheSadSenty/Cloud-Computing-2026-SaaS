# URL Shortener SaaS

A FastAPI REST API backed by PostgreSQL. Each organisation manages its own links;
anyone with a short URL can follow it. There is no web UI. The API schema is available
as JSON at `/openapi.json`.

| Plan | Maximum stored links |
| --- | ---: |
| Basic | 2 |
| Pro | 5 |

## Run locally

From the repository root, copy the template if you don't already have a `.env`
file, then set the PostgreSQL database name, user, and password in `.env`:

```sh
cp .env.template .env
```

Then start the stack with Docker Compose v2:

```sh
docker compose up --build --wait
```

Compose reads `.env` from the project directory. Keep
`SHORTENER_DATABASE__POSTGRES__PORT=5432` when using Compose: Alembic and the API
connect to PostgreSQL at `db:5432`. Once PostgreSQL is healthy, Compose runs
`alembic upgrade head` and starts the API at `http://127.0.0.1:8000` if the
migration succeeds. A fresh database has no tenants or links.

`docker compose down` keeps the PostgreSQL volume. PostgreSQL uses the database
name, user, and password from `.env` on first initialization. Editing `.env`
does not change these values in an existing database.

PostgreSQL is not published to the host by default. The development override
publishes port `5432` on all host interfaces. From the host, connect to
`127.0.0.1:5432`:

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build --wait
```

When running the app or Alembic directly from the project directory, settings
are read from `.env`, with environment variables taking precedence. Set the
host and port in `.env` to a PostgreSQL server reachable from the host. An
explicit `SHORTENER_DATABASE_URL` environment variable overrides these
settings.

The current migration initializes a fresh database. Databases at the old
Alembic revisions `0001` or `0002` cannot upgrade directly with this checkout.

## Use the API

```sh
API=http://127.0.0.1:8000

curl -i "$API/register" -H 'Content-Type: application/json' \
  -d '{"name":"Neighbourhood Library"}'
curl -i "$API/register" -H 'Content-Type: application/json' \
  -d '{"name":"Local Arts Centre"}'
```

Registration returns `201`, a `tenant_id`, the Basic plan and its limit, and a
`token`. Save the token from that response; the API returns it only once and
stores only its hash. Set `A_TOKEN` and `B_TOKEN` to the two returned tokens:

```sh
A="Authorization: Bearer $A_TOKEN"
B="Authorization: Bearer $B_TOKEN"

curl -i "$API/links" -H "$A" -H 'Content-Type: application/json' \
  -d '{"target_url":"https://example.org/a/campaign"}'
curl -i "$API/links" -H "$B" -H 'Content-Type: application/json' \
  -d '{"target_url":"https://example.org/b/campaign"}'
curl -i "$API/links" -H "$A"
curl -i "$API/links" -H "$B"
```

Each link create returns `201` and a body with `id`, `target_url`, `short_url`,
and `click_count`.
Set `B_ID` and `B_SHORT_URL` to the `id` and `short_url` from B's response:

```sh
curl -i "$API/links/$B_ID" -H "$B"   # 200: B's link
curl -i "$API/links/$B_ID" -H "$A"   # 404: A cannot see B's record
curl -i "$B_SHORT_URL"               # 307: public redirect with a Location header
curl -i "$API/links/$B_ID/stats" -H "$B" # {"id": ..., "click_count": 1}
```

| Method and path | Result |
| --- | --- |
| `POST /register` | Register a new Basic tenant and issue a bearer token (`201`). |
| `POST /links` | Create an HTTP(S) short link (`201`); at quota, return `409` with `detail.max_links`. |
| `GET /links` | Return the caller's `plan`, `max_links`, `links` with per-link counts, and `total_clicks` across those links. |
| `GET /links/{id}` | Return a link owned by the caller. |
| `GET /links/{id}/stats` | Return the redirect count for a link owned by the caller. |
| `DELETE /links/{id}` | Remove a link owned by the caller and free its quota slot (`204`). |
| `GET /r/{code}` | Redirect to the destination (`307`); no token required. |

All `/links` endpoints require a valid bearer token (`401` otherwise). Item
management returns `404` for both unknown and other tenants' IDs. If you want to
remove the sample links, send `DELETE /links/{id}` with each owner's token.

New links start with a click count of zero. The count measures redirects issued,
including repeat requests. When two creates compete for the final slot, one
gets `201` and the other gets `409`, even on separate workers.

## Assign the Pro plan

An operator can upgrade a registered tenant in PostgreSQL. Set `B_TENANT_ID` to
the `tenant_id` returned by registration:

```sh
docker compose exec -T db sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"' \
  sh -v tenant_id="$B_TENANT_ID" <<'SQL'
UPDATE tenants SET plan = 'Pro', max_links = 5 WHERE id = :'tenant_id';
SQL
```

## Back up PostgreSQL

PostgreSQL holds all user data: tenants, bearer-token hashes, links, and redirect
counts. The API has no separate file store. The backup script runs `pg_dump`
against a consistent PostgreSQL snapshot and writes `shortener.dump` and
`snapshot-utc.txt` to a new host directory outside the database volume. Run it
from the repository root while the `db` service is running:

```sh
sh scripts/backup.sh "$HOME/shortener-backups"
```

If you omit the destination, the script uses `$HOME/shortener-backups`.
