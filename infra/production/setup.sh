#!/bin/sh
# Builds the program and creates passwords, keys and certificates in this folder.
#   ./setup.sh [NAME OR ADDRESS ...]     under which cameras reach this computer, e.g. 192.168.1.20
set -eu
here=$(cd "$(dirname "$0")" && pwd)
image=${APP_IMAGE:-face-recognition:local}
config=${CONFIG_DIR:-$here}
docker build --tag "$image" "$here/../.."
docker run --rm --network none --user "$(id -u):$(id -g)" --volume "$config:/config" "$image" python -m fr_ops setup "$@"
echo "Next, in $here: docker compose up -d"
