#!/bin/sh
# Optional signed-distribution binary, extracted to the runner only.
set -eu
mkdir -p "$RUNNER_TEMP/ocr"
cd "$RUNNER_TEMP/ocr"
curl --fail --silent --show-error --max-time 15 -o reader.deb \
  https://archive.ubuntu.com/ubuntu/pool/universe/o/ocrad/ocrad_0.28-4build2_amd64.deb
echo 'f54e78c631da2d2be8fc6429538bfef019cb3e306913d12d7599fb828bbe0d7a  reader.deb' | sha256sum -c -
dpkg-deb --extract reader.deb .
./usr/bin/ocrad --version
