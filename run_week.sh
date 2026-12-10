#!/bin/bash
# Unattended full week: shift + dream for each simulated day. Freezes are auto-approved.
set -uo pipefail
cd "$(dirname "$0")"
for d in 1 2 3 4 5 6 7; do
  echo "################ DAY $d SHIFT ################"
  .venv/bin/python -u console.py run-day --approve-all
  echo "################ DAY $d DREAM ################"
  .venv/bin/python -u console.py dream --approve-all
done
.venv/bin/python -u console.py score
