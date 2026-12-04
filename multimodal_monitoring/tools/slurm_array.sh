#!/usr/bin/env bash
# One Slurm array task = one shard of an experiment. Used for the offline anchor (an open VLM, `hf:` reader or monitor),
# which needs a GPU; Claude runs need none. Submit from the multimodal_monitoring folder:
#
#   sbatch --array=0-3 --gres=gpu:1 --partition=<gpu partition> [--account=<account>] tools/slurm_array.sh configs/<anchor config>.yaml
#   sbatch --dependency=afterok:<job id> --partition=<any partition> tools/slurm_array.sh --analyze results/<run_id>
#
# Task I of an N-task array runs `--shard I/N`. Shards resume after a requeue, so resubmitting the same array finishes
# what is missing. Partition, account and GPU names are site-specific and not yet known (docs/DECISIONS_D2.md).
#
#SBATCH --job-name=d2
#SBATCH --output=slurm-%x-%A_%a.out
#SBATCH --time=24:00:00
#SBATCH --requeue

set -euo pipefail

ROOT="${SLURM_SUBMIT_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
PY="$ROOT/.venv/bin/python"
export HF_HOME="${HF_HOME:-$ROOT/.hf}"        # set HF_HOME to a large shared disk before submitting
export PYTHONUNBUFFERED=1
cd "$ROOT"

if [[ "${1:-}" == "--analyze" ]]; then
    exec "$PY" -m screen_gap.analyze --run "${2:?missing run dir}"
fi

config="${1:?usage: slurm_array.sh <config> | --analyze <run dir>}"
index="${SLURM_ARRAY_TASK_ID:-0}"
count="${SLURM_ARRAY_TASK_COUNT:-${SHARDS:-1}}"   # older Slurm lacks TASK_COUNT: export SHARDS=N then
echo "$(date -Is) host $(hostname) config $config shard $index/$count"
command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true
"$PY" -m screen_gap.run --config "$config" --shard "$index/$count"
