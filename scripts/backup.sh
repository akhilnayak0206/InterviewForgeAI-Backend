#!/usr/bin/env bash
# Save the database and the uploaded files. The app keeps running.
#
#   ./scripts/backup.sh
#
# Creates ~/forgeai-backups/<date and time>/ with
#   database.dump    everything in PostgreSQL
#   uploads.tar.gz   the uploaded PDFs
#   SHA256SUMS       to notice a damaged file later
#
# Not saved: .env.docker (keep the keys in a password manager) and Redis (only queue,
# limits and short-lived data; lost jobs are found again by the worker).
# Old backups are never deleted. Copy one to another disk now and then.
source "$(dirname "${BASH_SOURCE[0]}")/backup-settings.sh"

target="$BACKUP_DIR/$(date +%Y-%m-%d_%H-%M-%S)"
unfinished="$target.unfinished" # renamed at the very end, so a real name means complete
mkdir -p "$BACKUP_DIR"
mkdir "$unfinished"

# The database first: a file uploaded in between is then extra, and never missing.
say "Saving the database"
docker exec "$POSTGRES_CONTAINER" pg_dump -Fc -U "$DATABASE_USER" "$DATABASE" >"$unfinished/database.dump"
say "Saving the uploaded files"
uploads_tar ro -cz . >"$unfinished/uploads.tar.gz"
(cd "$unfinished" && sha256sum database.dump uploads.tar.gz >SHA256SUMS)

mv "$unfinished" "$target"
echo "✔ Saved in $target ($(du -sh "$target" | cut -f1))"
