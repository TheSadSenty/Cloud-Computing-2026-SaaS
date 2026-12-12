#!/bin/sh
set -eu
umask 077

if [ "$#" -gt 1 ]; then
    printf 'Usage: sh scripts/backup.sh [backup-directory]\n' >&2
    exit 2
fi

backup_dir=${1:-"$HOME/shortener-backups"}
mkdir -p -- "$backup_dir"
staging_dir=$(mktemp -d -- "$backup_dir/.shortener-XXXXXX")
trap 'rm -f -- "$staging_dir/shortener.dump" "$staging_dir/snapshot-utc.txt" "$staging_dir/backup.log"; rmdir -- "$staging_dir"' EXIT
trap 'exit 1' HUP INT TERM

# Keep the exporting transaction open until pg_dump finishes using its snapshot.
if ! docker compose exec -T db sh -ec '
    export PGDATABASE="$POSTGRES_DB" PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD"
    exec psql -X -q -w -v ON_ERROR_STOP=1
' >"$staging_dir/shortener.dump" 2>"$staging_dir/backup.log" <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT pg_export_snapshot() AS snapshot_id,
       to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS snapshot_utc
\gset
\setenv SHORTENER_SNAPSHOT :snapshot_id
\! pg_dump --format=custom --no-password --snapshot="$SHORTENER_SNAPSHOT"
\if :SHELL_ERROR
    \warn pg_dump failed.
\else
    \warn snapshot_utc :snapshot_utc
\endif
ROLLBACK;
SQL
then
    cat "$staging_dir/backup.log" >&2
    exit 1
fi

snapshot_utc=$(sed -n 's/^snapshot_utc //p' "$staging_dir/backup.log")
sed '/^snapshot_utc /d' "$staging_dir/backup.log" >&2
if [ -z "$snapshot_utc" ] || [ ! -s "$staging_dir/shortener.dump" ]; then
    printf 'Backup failed: missing archive or snapshot timestamp.\n' >&2
    exit 1
fi

printf '%s\n' "$snapshot_utc" >"$staging_dir/snapshot-utc.txt"
rm -- "$staging_dir/backup.log"
backup="$backup_dir/shortener-$(date -u +%Y%m%dT%H%M%SZ)-${staging_dir##*-}"
mv -T -- "$staging_dir" "$backup"
trap - EXIT

printf 'Backup: %s/shortener.dump\nSnapshot (UTC): %s\n' "$backup" "$snapshot_utc"
