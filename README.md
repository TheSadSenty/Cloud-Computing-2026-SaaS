# URL Shortener SaaS

A FastAPI REST API backed by PostgreSQL. Each organisation manages its own links;
anyone with a short URL can follow it. There is no web UI. The API schema is available
as JSON at `/openapi.json`.

| Plan | Maximum stored links |
| --- | ---: |
| Basic | 2 |
| Pro | 5 |

## Run locally

From the [project repository](https://github.com/TheSadSenty/Cloud-Computing-2026-SaaS),
copy the template and set the PostgreSQL database name, user, and password in
`.env`:

```sh
cp .env.template .env
```

Then start the stack with Docker Compose v2:

```sh
docker compose up --build --wait
```

Compose reads `.env` from the project directory. PostgreSQL uses those
credentials on first initialization, and both Alembic and the API connect to
`db:5432` inside Compose. Once PostgreSQL is healthy, Compose runs
`alembic upgrade head` and starts the API at `http://127.0.0.1:8000` if the
migration succeeds. A fresh database has no tenants or links.

`docker compose down` keeps the PostgreSQL volume. If you already have a
volume, use its existing database name, user, and password; editing `.env`
does not change them in PostgreSQL.

To publish PostgreSQL at `127.0.0.1:5432` for local development, start the stack
with the development override:

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build --wait
```

When running the app or Alembic directly from the project directory, settings
are read from `.env`, with environment variables taking precedence. Set the
host and port in `.env` to a PostgreSQL server reachable from the host. An
explicit `SHORTENER_DATABASE_URL` environment variable still overrides these
settings.

Existing tenants and links are preserved. If you are upgrading a database from
before registration was added, export its previous `SHORTENER_TOKEN_A` and
`SHORTENER_TOKEN_B` and run the one-time credential migration:

```sh
docker compose run --rm --build -e SHORTENER_TOKEN_A -e SHORTENER_TOKEN_B prestart
```

Databases already using registration have their credentials stored as hashes.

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

Click counts measure redirects issued, including repeat requests. Existing links
start at zero after the upgrade. When two creates compete for the final slot,
one gets `201` and the other gets `409`, even on separate workers.

## Assign the Pro plan

An operator can upgrade a registered tenant in PostgreSQL. Set `B_TENANT_ID` to
the `tenant_id` returned by registration:

```sh
docker compose exec -T db sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"' \
  sh -v tenant_id="$B_TENANT_ID" <<'SQL'
UPDATE tenants SET plan = 'Pro', max_links = 5 WHERE id = :'tenant_id';
SQL
```

## Acceptance checks

The suite registers its own tenants, promotes one to Pro in the test database,
and removes the tenants and links it creates. Use a dedicated Compose project
for the checks; first stop any other stack using port 8000:

```sh
docker compose -p shortener-check up --build --wait
docker compose -p shortener-check run --rm --no-deps \
  -v "$PWD:/source:ro" -w /source \
  -e UV_PROJECT_ENVIRONMENT=/tmp/shortener-tests \
  -e SHORTENER_TEST_URL=http://backend:8000 \
  backend uv run --locked --group tests pytest -q -s -p no:cacheprovider
docker compose -p shortener-check down
```

The suite prints the requests and responses. See the [design brief](DESIGN.md)
and [acceptance results](ACCEPTANCE.md).

## Practical Work 7: Back up PostgreSQL

PostgreSQL holds all user data: tenants, bearer-token hashes, links, and redirect
counts. The API has no separate file store. The backup script runs `pg_dump`
against a consistent PostgreSQL snapshot and writes `shortener.dump` and
`snapshot-utc.txt` to a new host directory outside the database volume. Use it
from the repository directory while the database service is running:

```sh
sh scripts/backup.sh "$HOME/shortener-backups"
```

For the experiment, use `curl` and `jq` and start a dedicated, empty Compose
project. Stop any other stack using port 8000 first.

```sh
export COMPOSE_PROJECT_NAME="shortener-work7-$(date -u +%Y%m%d%H%M%S)"
docker compose up --build --wait
API=http://127.0.0.1:8000

register() {
  curl -fsS "$API/register" -H 'Content-Type: application/json' \
    -d "{\"name\":\"Work 7 tenant $1\"}"
}

A=$(register A)
B=$(register B)
A_TOKEN=$(printf '%s' "$A" | jq -er '.token')
B_TOKEN=$(printf '%s' "$B" | jq -er '.token')
A_TENANT_ID=$(printf '%s' "$A" | jq -er '.tenant_id')

docker compose exec -T db sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"' \
  sh -v ON_ERROR_STOP=1 -v tenant_id="$A_TENANT_ID" <<'SQL'
UPDATE tenants SET plan = 'Pro', max_links = 5 WHERE id = :'tenant_id';
SQL

create_link() {
  curl -fsS "$API/links" -H "Authorization: Bearer $1" \
    -H 'Content-Type: application/json' \
    -d "{\"target_url\":\"https://example.org/backup-test/$2\"}"
}

list_links() {
  curl -fsS "$API/links" -H "Authorization: Bearer $1" |
    jq '{plan, links: [.links[] | {id, target_url}]}'
}

for n in 1 2 3 4; do create_link "$A_TOKEN" "$n"; done
create_link "$B_TOKEN" 5
list_links "$A_TOKEN"
list_links "$B_TOKEN"  # 4 + 1 = 5 links

sh scripts/backup.sh "$HOME/shortener-backups"
```

Once the backup succeeds, record the archive path and snapshot timestamp, then
create the last two links in the same shell:

```sh
create_link "$A_TOKEN" 6
create_link "$B_TOKEN" 7
list_links "$A_TOKEN"
list_links "$B_TOKEN"  # 5 + 2 = 7 links
```

Save the record IDs and URLs from both listings. Keep the bearer tokens privately
for the recovery experiment; only their hashes are in the backup.
See the [Work 7 report](WORK7.md) for the recorded snapshot and API results.
