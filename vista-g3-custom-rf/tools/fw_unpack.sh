#!/usr/bin/env bash
# Unpack a DJI IMaH firmware container (.sig) with dji_imah_fwsig.py using the V1-era keys.
# Read-only on the firmware: writes only unpacked chunks into work/fw/.
# usage: tools/fw_unpack.sh <name>     # unpacks work/fw/<name>.sig  (e.g. fw_unpack.sh cp)
set -euo pipefail
name=${1:?usage: fw_unpack.sh <name>  (unpacks work/fw/<name>.sig)}
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root/work/fw"
exec "$root/.venv/bin/python" "$root/ref/dji-firmware-tools/dji_imah_fwsig.py" \
  -vv -f -k PRAK-2017-08 -k UFIE-2018-07 -k TBIE-2018-07 -u -i "${name}.sig"
