#!/usr/bin/env bash
# 一键复跑 PilotDeck ACPs-R 证据：
#   pytest → demo → 独立 oracle check-trace → 独立 oracle verify-ledger
#
# 产物：
#   evidence/demo/{audit-ledger.jsonl,trace.json,conformance-cases.json,report.json,summary.md}
#   evidence/oracle/check-trace.json
#   evidence/oracle/verify-ledger.json
#   evidence/verify-output.txt（本次运行的完整终端输出）
#
# 环境变量（均可选）：
#   ACPS_PILOTDECK_PYTHON  运行 pytest/demo 的 Python（默认取本仓库 .venv，其次主检出 .venv）
#   ACPS_TESTTOOLS         独立 oracle 仓库目录（默认自动寻找同级 / 主检出 testtools）
#   ACPS_ORACLE_PYTHON     oracle 的 Python（默认 <testtools>/.venv/bin/python）
#
# oracle 命令始终在 PYTHONPATH=<testtools>/src 下运行，不把生产核心或本仓库 src
# 放进它的 import 路径（独立性边界）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# ---------------------------------------------------------------- locate Python
PYTHON="${ACPS_PILOTDECK_PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for candidate in \
    "$ROOT/.venv/bin/python" \
    "$ROOT/../../../zhangruiyi-felix-acps-program/zhangruiyi-felix-pilotdeck/.venv/bin/python" \
    "$ROOT/../zhangruiyi-felix-pilotdeck/.venv/bin/python" \
    "$ROOT/../.venv/bin/python"; do
    if [ -x "$candidate" ]; then
      PYTHON="$candidate"
      break
    fi
  done
fi
if [ -z "$PYTHON" ]; then
  PYTHON="$(command -v python3 || true)"
fi
if [ -z "$PYTHON" ] || [ ! -x "$PYTHON" ]; then
  echo "verify: no usable Python found (set ACPS_PILOTDECK_PYTHON)" >&2
  exit 2
fi

# --------------------------------------------------------- locate testtools/oracle
TESTTOOLS="${ACPS_TESTTOOLS:-}"
if [ -z "$TESTTOOLS" ]; then
  for candidate in \
    "$ROOT/../zhangruiyi-felix-testtools" \
    "$ROOT/../../../zhangruiyi-felix-acps-program/zhangruiyi-felix-testtools"; do
    if [ -f "$candidate/src/acps_oracle/cli.py" ]; then
      TESTTOOLS="$(cd "$candidate" && pwd)"
      break
    fi
  done
fi
if [ -z "$TESTTOOLS" ] || [ ! -f "$TESTTOOLS/src/acps_oracle/cli.py" ]; then
  echo "verify: cannot locate zhangruiyi-felix-testtools (set ACPS_TESTTOOLS)" >&2
  exit 2
fi
TESTTOOLS="$(cd "$TESTTOOLS" && pwd)"

ORACLE_PYTHON="${ACPS_ORACLE_PYTHON:-}"
if [ -z "$ORACLE_PYTHON" ]; then
  if [ -x "$TESTTOOLS/.venv/bin/python" ]; then
    ORACLE_PYTHON="$TESTTOOLS/.venv/bin/python"
  else
    ORACLE_PYTHON="$PYTHON"
  fi
fi

DEMO_DIR="$ROOT/evidence/demo"
ORACLE_DIR="$ROOT/evidence/oracle"
mkdir -p "$DEMO_DIR" "$ORACLE_DIR"

# The project package lives in src/; the shared core is installed in the venv.
export PYTHONPATH="$ROOT/src"

{
  echo "== pytest =="
  "$PYTHON" -m pytest -o addopts= -q
  echo
  echo "== demo =="
  "$PYTHON" -m pilotdeck_acps.cli demo --out "$DEMO_DIR"
  echo
  echo "== oracle check-trace =="
  PYTHONPATH="$TESTTOOLS/src" "$ORACLE_PYTHON" -m acps_oracle.cli check-trace \
    "$DEMO_DIR/conformance-cases.json" --out "$ORACLE_DIR/check-trace.json"
  echo
  echo "== oracle verify-ledger =="
  PYTHONPATH="$TESTTOOLS/src" "$ORACLE_PYTHON" -m acps_oracle.cli verify-ledger \
    "$DEMO_DIR/audit-ledger.jsonl" --out "$ORACLE_DIR/verify-ledger.json"
  echo
  echo "== verify: PASS =="
} 2>&1 | tee "$ROOT/evidence/verify-output.txt"
