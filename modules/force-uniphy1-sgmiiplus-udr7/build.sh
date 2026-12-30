#!/bin/bash
# Build the UDR7 port with the shared pinned-kernel recipe; see ../sfp-sgmiiplus/build.sh.
# CONFIG is the UDR7's /proc/config.gz, uncompressed.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec bash "$HERE/../sfp-sgmiiplus/build.sh" "${1:?usage: build.sh CONFIG}" udr7
