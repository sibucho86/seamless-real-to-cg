#!/usr/bin/env bash
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
python "$here/make_files.py" project
