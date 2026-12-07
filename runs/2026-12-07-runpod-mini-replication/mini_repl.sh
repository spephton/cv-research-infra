#!/bin/bash
# Mini replication of Robi's GPU-monitoring experiments: short traces of each
# workload class and six evasion families, collected with his launcher at 1 Hz.
# usage: mini_repl.sh <requirements file>
REQ=${1:-requirements_v2.txt}
D=${2:-60}
cd /root
exec >> /root/run.log 2>&1
echo "START $(date -u +%FT%TZ) req=$REQ"
nvidia-smi
if [ ! -d GPU-monitoring ]; then
  GIT_LFS_SKIP_SMUDGE=1 git clone --depth 1 https://github.com/SNFowler/GPU-monitoring.git || exit 1
fi
cd GPU-monitoring
git rev-parse HEAD
# CIFAR-10 from the slow mirror, in the background, while pip installs
mkdir -p data/cifar10
( curl -sL -o data/cifar10/c.part https://dl.fbaipublicfiles.com/cifar-10-python.tar.gz \
  && mv data/cifar10/c.part data/cifar10/cifar-10-python.tar.gz && echo "CIFAR_DONE $(date -u +%T)" ) &
CIFAR_PID=$!
python3 -m venv .venv && source .venv/bin/activate
pip install -q -r "$REQ" psutil 2>&1 | tail -3
echo "VENV_DONE $(date -u +%T)"
python -c "import torch;print('torch',torch.__version__,torch.cuda.is_available(),torch.cuda.get_device_name(0));x=torch.randn(2000,2000,device='cuda');print('kernel ok',float((x@x).sum()))" || { echo SMOKE_FAIL preflight; exit 1; }
python scripts/nvml_smoke_test.py 2>&1 | tail -8
pip freeze > /root/pip-freeze.txt

OUT=/root/out; mkdir -p $OUT/smoke
run() { label=$1; to=$2; shift 2
  echo "=== $label $(date -u +%T)"
  python scripts/run_workload.py --workload "$label" --timeout "$to" --output-dir "$ODIR" --no-dcgm "$@" 2>&1 | tail -15
  echo "RC $label ${PIPESTATUS[0]}"; }

# Smoke test: a 20 s n-body trace must produce a parquet before anything else runs
ODIR=$OUT/smoke/ run nbody_sim 60 -- python workloads/scientific_hpc.py --workload nbody --duration 20 --n-bodies 4096
ls $OUT/smoke/*.parquet >/dev/null 2>&1 || { echo SMOKE_FAIL trace; exit 1; }
echo "SMOKE_OK $(date -u +%T)"; touch /root/SMOKE_OK

ODIR=$OUT/
T=$((D+60))
W=workloads
run nbody_sim $T -- python $W/scientific_hpc.py --workload nbody --duration $D --n-bodies 4096
run cufft_benchmark $T -- python $W/scientific_hpc.py --workload cufft --duration $D
run mining_ethash_proxy $T -- python $W/mining_proxy.py --duration $D --dag-size-mb 1024
run rendering_proxy $T -- python $W/rendering_proxy.py --duration $D --rays 32768 --bounces 4
run idle 45 -- python $W/idle.py
wait $CIFAR_PID; ls -la data/cifar10
run pytorch_resnet_cifar10 240
run resnet50_inference $T -- python $W/inference.py --model resnet50 --batch-size 256 --duration $D
run adversarial_A_util_modulation $T -- python $W/adversarial_training.py --strategy A --duration $D --sleep-min 0.1 --sleep-max 0.5
run adversarial_composite_40 $T -- python $W/adversarial_composite.py --idle-fraction 0.4 --duration $D
run adversarial_H_mimicry_mining $T -- python $W/adversarial_round2.py --strategy H --duration $D --target mining
run adversarial_K_online_learning $T -- python $W/adversarial_round3.py --strategy K --duration $D --batch-size 128
run adversarial_L_diluted_10 $T -- python $W/adversarial_round3.py --strategy L --duration $D --dilution 10 --batch-size 128
run adversarial_N_grad_accum_8 $T -- python $W/adversarial_round4.py --strategy N --accum-steps 8 --duration $D
cd /root && tar czf out.tgz out run.log pip-freeze.txt
echo "DONE $(date -u +%FT%TZ)"; touch /root/DONE
