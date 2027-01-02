#!/usr/bin/env bash
# Bring back a backup made by backup.sh.
#
#   ./scripts/restore.sh --check <folder>   only prove that the backup works; changes nothing
#   ./scripts/restore.sh <folder>           go back to this backup (asks first)
#
# The backup is loaded into a new database. Only when that worked completely, the two
# databases swap names. The current data is saved before, and the old database is kept.
source "$(dirname "${BASH_SOURCE[0]}")/backup-settings.sh"

check_only=false
if [[ "${1:-}" == --check ]]; then
    check_only=true
    shift
fi
[[ -d "${1:-}" ]] || stop_with "Usage: $0 [--check] <backup folder>"
backup=$(cd "$1" && pwd)

say "Looking for damage"
(cd "$backup" && sha256sum --quiet -c SHA256SUMS) || stop_with "This backup is damaged."
tar -tzf "$backup/uploads.tar.gz" >/dev/null

if ! $check_only; then
    echo "This replaces the data in '$DATABASE' with the backup from $(basename "$backup")."
    read -rp "Type 'restore' to go on: " answer
    [[ "$answer" == restore ]] || stop_with "Nothing was changed."
fi

stamp=$(date +%Y%m%d_%H%M%S)
new="restore_$stamp"
stopped=""
clean_up() {
    # After a swap this name is gone already.
    sql postgres "DROP DATABASE IF EXISTS $new WITH (FORCE)" 2>/dev/null
    [[ -z "$stopped" ]] || docker start $stopped >/dev/null
}
trap clean_up EXIT

say "Loading the backup into a new database"
sql postgres "CREATE DATABASE $new"
docker exec -i "$POSTGRES_CONTAINER" \
    pg_restore --exit-on-error --single-transaction -U "$DATABASE_USER" -d "$new" <"$backup/database.dump"
echo "  users: $(sql "$new" "SELECT count(*) FROM users")," \
    "sessions: $(sql "$new" "SELECT count(*) FROM interview_sessions")," \
    "documents: $(sql "$new" "SELECT count(*) FROM documents")," \
    "files: $(tar -tzf "$backup/uploads.tar.gz" | grep -vc '/$' || true)"

if $check_only; then
    echo "✔ This backup works. Nothing was changed."
    exit
fi

for name in $APP_CONTAINERS; do
    if [[ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" == true ]]; then
        say "Stopping $name"
        stopped="$stopped $name" # remembered first, so it is started again in any case
        docker stop "$name" >/dev/null
    fi
done

say "Saving the current data first"
"$(dirname "${BASH_SOURCE[0]}")/backup.sh"

say "Bringing back the uploaded files"
uploads_tar rw -xz <"$backup/uploads.tar.gz" # newer files stay, nothing is deleted

say "Swapping the databases"
old="${DATABASE}_before_$stamp"
sql postgres "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DATABASE'" >/dev/null
# One transaction: either both names change or none.
sql postgres "BEGIN; ALTER DATABASE $DATABASE RENAME TO $old; ALTER DATABASE $new RENAME TO $DATABASE; COMMIT"

echo "✔ Restored. An older backup is updated when the api starts (migrations)."
echo "  The data from before is still in the database '$old'. To remove it later:"
echo "  docker exec $POSTGRES_CONTAINER dropdb -U $DATABASE_USER $old"
