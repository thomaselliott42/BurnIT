#!/usr/bin/env bash
# Build BurnIT for this computer (macOS or Linux) and pack it up to hand to people.
#
#   ./build.sh
#
# Makes dist/BurnIT-macOS-<arch>.zip (BurnIT.app inside) or dist/BurnIT-linux-<arch>.tar.gz.
# For Windows, run build.bat on a Windows PC. GitHub builds all three: see .github/workflows.
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
"$PY" -m venv .build-venv
source .build-venv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt pyinstaller

rm -rf build dist
python -m PyInstaller --noconfirm BurnIT.spec

ARCH="$(uname -m)"
VERSION="$(python -c 'import burnit; print(burnit.__version__)')"
case "$(uname -s)" in
  Darwin)
    # Ad-hoc signing lets the app run on Apple silicon. It isn't notarised by Apple, so the first
    # time, people allow it in System Settings > Privacy & Security > Open Anyway.
    codesign --force --deep --sign - dist/BurnIT.app || true
    ditto -c -k --keepParent dist/BurnIT.app "dist/BurnIT-${VERSION}-macOS-${ARCH}.zip"
    echo "Built dist/BurnIT-${VERSION}-macOS-${ARCH}.zip"
    ;;
  Linux)
    tar -czf "dist/BurnIT-${VERSION}-linux-${ARCH}.tar.gz" -C dist BurnIT
    echo "Built dist/BurnIT-${VERSION}-linux-${ARCH}.tar.gz"
    ;;
esac
