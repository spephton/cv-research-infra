# CV research infrastructure


# Questions:
- What existing platforms provide the NVML hardware level access required to implement the verification system described in Robi’s paper
- Runpod? yes
- Vast? yes
Custom cluster/hypervisor level changes? Not required
Rent-a-gpu on public cloud: yes
Non-nVidia hardware
Limitations: same as Robi – we’re not implementing the bottom three layers of the chain of trust
Secure boot (can’t without hardware access)
Authenticated telemetry channel (although we could!)
Tamper-resistant NVML read path (requires hypervisor level access)




Integration surface

What is DCGM?
Data Center GPU Manager is NVIDIA's toolset for managing and monitoring its GPUs. It is a daemon built on top of NVML that adds health checks, a Prometheus exporter, and the extra profiling counters (tensor-core activity, NVLink traffic) that Rahman flagged as untested.
THEREFORE: Prometheus api surface (we’re already expecting to deal with metrics, this makes sense)
Any mocks can just be prometheus senders


Bibliography
https://www.robirahman.com/assets/papers/rahman2026telemetry.pdf
Describes hardware level privacy preserving monitoring and classification of inference vs non-inference workloads. Uses NVML low level signals to remove impact on perf
Limited to 6 gpus. Does infra exist that lets that research scale up on publicly available platforms? Are there platforms with gpus that would sponsor us? What level of access is required and where does the chain of trust start? Hypervisor?
If no publicly available platforms are available, what are some possible alternatives for getting this level of access and how much work do they involve?
Building own cluster (out of scope I think)
Sponsored access to baremetal hardware already set up by someone in network (datacenter provider etc?)
BDRG to get access to a rack for experiment purposes?
Something else
How hard is it to implement something emulating this in software? What are the limitations of this?
Failing that, can we mock GPU data? How much value would that add?
