#!/bin/bash
# Runs a command in the Rattle build container, starting it first if needed.
#   env/dev.sh                  open a shell
#   env/dev.sh CMD [ARG]..      run a command (in /work)
#   env/dev.sh --build          (re)build the image
#
# /work  is the Docker volume `rattle-work`: the Rattle checkout, the compiler, Bazel's outputs.
# /proj  is this folder on the Mac.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
image=rattle-dev
name=rattle-dev

if [ "${1:-}" = "--build" ]; then
    exec docker build --platform linux/amd64 -t "$image" "$here/env"
fi

if [ -z "$(docker ps -q -f "name=^${name}$")" ]; then
    if [ -n "$(docker ps -aq -f "name=^${name}$")" ]; then
        docker start "$name" > /dev/null
    else
        docker run -d --name "$name" --platform linux/amd64 \
            -v rattle-work:/work -v "$here":/proj \
            "$image" > /dev/null
        docker exec "$name" mkdir -p /work/home
    fi
fi

if [ $# -eq 0 ]; then
    exec docker exec -it "$name" bash
fi
exec docker exec "$name" "$@"
