#!/bin/bash
# Toy check with the real observer (Llama-3.1-8B-Instruct, layer 30) on the local MRT pool: make toy-run as a Slurm job.
#
# Once, on the login node (it has internet; compute nodes may not), from monitor_faithfulness/:
#   1. copy data/mrt from the laptop (docs/HANDOFF.md)
#   2. pick a cache with room for the model (about 16 GB), and use the same one when submitting:
#        export HF_HOME=/path/to/project/or/scratch/hf
#   3. download the gated model, token inline (the job itself runs offline and never needs the token):
#        printf 'HF token: '; read -rs T; echo; HF_TOKEN=$T .venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('meta-llama/Llama-3.1-8B-Instruct')"; unset T
# Submit from monitor_faithfulness/, with HF_HOME exported as above:
#   mkdir -p results && sbatch scripts/toy_run.sbatch     log: results/slurm-<job id>.out
#
# V100s are excluded: no bfloat16, and too little memory for 8B at 32k tokens. That leaves the A100, L40S and RTX PRO 6000.
#SBATCH --job-name=mf-toy
#SBATCH --partition=gpu
#SBATCH --gres=gpu:1
#SBATCH --exclude=v100-f-[01-19],v100l-f-[01-06]
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=08:00:00
#SBATCH --output=results/slurm-%j.out

set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
export HF_HUB_OFFLINE=1
nvidia-smi --query-gpu=name,memory.total --format=csv
make toy-run
