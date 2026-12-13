#!/bin/sh
set -eu
umask 077

usage() {
    printf 'Usage: sh scripts/backup.sh backup [directory]\n       sh scripts/backup.sh restore <dump-file>\n' >&2
    exit 2
}

run_in_db() {
    docker compose exec -T db sh -ec '
        export PGPASSWORD="$POSTGRES_PASSWORD"
        exec "$@" --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" --no-password
    ' sh "$@"
}

case ${1:-} in
    backup)
        [ "$#" -le 2 ] || usage
        backup_dir=${2:-"$HOME/shortener-backups"}
        mkdir -p -- "$backup_dir"
        backup="$backup_dir/shortener-$(date -u +%Y%m%dT%H%M%SZ).dump"
        staging_file=$(mktemp -- "$backup_dir/.shortener-XXXXXX")
        trap 'rm -f -- "$staging_file"' EXIT
        trap 'exit 1' HUP INT TERM

        run_in_db pg_dump --format=custom >"$staging_file"
        if [ ! -s "$staging_file" ]; then
            printf 'Backup failed: pg_dump produced an empty archive.\n' >&2
            exit 1
        fi
        # Some versions of mv report success when -n skips an existing file.
        if ! mv -nT -- "$staging_file" "$backup" || [ -e "$staging_file" ]; then
            printf 'Could not save backup: %s\n' "$backup" >&2
            exit 1
        fi
        printf 'Backup: %s\n' "$backup"
        ;;
    restore)
        [ "$#" -eq 2 ] || usage
        if [ ! -f "$2" ] || [ ! -s "$2" ]; then
            printf 'Restore requires a non-empty dump file: %s\n' "$2" >&2
            exit 1
        fi
        run_in_db pg_restore --single-transaction <"$2"
        printf 'Restored: %s\n' "$2"
        ;;
    *)
        usage
        ;;
esac
