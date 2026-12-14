#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 tools/doctor.py "$@"
python3 tools/topics.py rank cases/topics.csv
python3 tools/topics.py review cases/review.csv
