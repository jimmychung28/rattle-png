#!/bin/bash
# Downloads PngSuite (Willem van Schaik's test images) into tests/pngsuite, which git ignores.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p pngsuite
[ -n "$(ls pngsuite/*.png 2> /dev/null)" ] && { echo "tests/pngsuite already has files"; exit 0; }
curl -fsSL http://www.schaik.com/pngsuite/PngSuite-2017jul19.tgz | tar -xz -C pngsuite
ls pngsuite/*.png | wc -l
