#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
prefix="${HIGHHX_INSTALL_DIR:-$HOME/.local/share/highhxapp/venv}"
case "$prefix" in /*) ;; *) echo 'Use an absolute HIGHHX_INSTALL_DIR' >&2; exit 2;; esac
if [ -e "$prefix" ] && [ ! -f "$prefix/pyvenv.cfg" ]; then
  echo 'Choose a new directory or an existing virtual environment.' >&2
  exit 2
fi
"${PYTHON:-python3}" -m venv "$prefix"
"$prefix/bin/python" -m pip install --upgrade ".[media,vault,markdown,transcode,collaboration,identity,conferencing,mcp]"
"$prefix/bin/python" -m pip check
"$prefix/bin/highhxapp" --version
printf 'Launch with "%s/bin/highhxapp"\n' "$prefix"
