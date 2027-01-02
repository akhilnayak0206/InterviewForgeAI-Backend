# Shared by backup.sh and restore.sh. Every value can be changed through the environment.
set -euo pipefail
umask 077 # backups hold personal data: only you may read them

: "${BACKUP_DIR:=$HOME/forgeai-backups}"
: "${POSTGRES_CONTAINER:=forgeai-postgres}"
: "${APP_CONTAINERS=forgeai-api forgeai-worker}"
: "${UPLOADS_VOLUME:=forgeai_uploads_data}"
: "${DATABASE:=interview_forge}"
: "${DATABASE_USER:=forgeai}"

say() { echo "→ $*"; }
stop_with() { echo "✘ $*" >&2; exit 1; }

sql() { # sql <database> <command>
    docker exec "$POSTGRES_CONTAINER" psql -v ON_ERROR_STOP=1 -qAtU "$DATABASE_USER" -d "$1" -c "$2"
}

# tar inside a small container, because only Docker can read its volumes.
# The postgres image is used since it is always there. No network, no other mounts.
uploads_tar() { # uploads_tar <rw|ro> <tar arguments>
    local access=$1 image
    shift
    image=$(docker inspect -f '{{.Config.Image}}' "$POSTGRES_CONTAINER")
    docker run --rm -i --network none --entrypoint tar \
        -v "$UPLOADS_VOLUME:/uploads:$access" "$image" -C /uploads "$@"
}

docker exec "$POSTGRES_CONTAINER" pg_isready -qU "$DATABASE_USER" ||
    stop_with "The database container '$POSTGRES_CONTAINER' is not running."
docker volume inspect "$UPLOADS_VOLUME" >/dev/null 2>&1 ||
    stop_with "There is no volume '$UPLOADS_VOLUME'."
