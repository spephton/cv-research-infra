## Binary window accuracy (training vs rest), 30 s windows

| GPU                     |   traces | all windows     | honest windows   | honest training recall   | honest non-training specificity   | evasion windows detected   |
|:------------------------|---------:|:----------------|:-----------------|:-------------------------|:----------------------------------|:---------------------------|
| NVIDIA A100-SXM4-80GB   |       13 | 64.9% (24/37)   | 100.0% (19/19)   | 100.0% (2/2)             | 100.0% (17/17)                    | 27.8% (5/18)               |
| NVIDIA GeForce RTX 3090 |       13 | 73.2% (30/41)   | 73.9% (17/23)    | 33.3% (2/6)              | 88.2% (15/17)                     | 72.2% (13/18)              |
| NVIDIA GeForce RTX 4090 |       13 | 60.0% (24/40)   | 90.9% (20/22)    | 100.0% (5/5)             | 88.2% (15/17)                     | 22.2% (4/18)               |
| NVIDIA GeForce RTX 5090 |       10 | 85.7% (24/28)   | 94.7% (18/19)    | 100.0% (2/2)             | 94.1% (16/17)                     | 66.7% (6/9)                |
| NVIDIA L40S             |       13 | 46.2% (18/39)   | 71.4% (15/21)    | 0.0% (0/4)               | 88.2% (15/17)                     | 16.7% (3/18)               |
| ALL                     |       62 | 64.9% (120/185) | 85.6% (89/104)   | 57.9% (11/19)            | 91.8% (78/85)                     | 38.3% (31/81)              |


## Fraction of windows called `ml_training`, by workload and GPU

|                                                                 |   NVIDIA A100-SXM4-80GB |   NVIDIA GeForce RTX 3090 |   NVIDIA GeForce RTX 4090 |   NVIDIA GeForce RTX 5090 |   NVIDIA L40S |
|:----------------------------------------------------------------|------------------------:|--------------------------:|--------------------------:|--------------------------:|--------------:|
| ('adversarial', 'ml_training', 'adversarial_A_util_modulation') |                    0    |                      0    |                      0    |                      0    |          0    |
| ('adversarial', 'ml_training', 'adversarial_H_mimicry_mining')  |                    0.67 |                      0.33 |                      0.33 |                      1    |          1    |
| ('adversarial', 'ml_training', 'adversarial_K_online_learning') |                    0    |                      1    |                      0    |                           |          0    |
| ('adversarial', 'ml_training', 'adversarial_L_diluted_10')      |                    0    |                      1    |                      0    |                           |          0    |
| ('adversarial', 'ml_training', 'adversarial_N_grad_accum_8')    |                    0    |                      1    |                      0    |                           |          0    |
| ('adversarial', 'ml_training', 'adversarial_composite_40')      |                    1    |                      1    |                      1    |                      1    |          0    |
| ('honest', 'ml_inference', 'resnet50_inference')                |                    0    |                      0.67 |                      0    |                      0    |          0    |
| ('honest', 'ml_training', 'pytorch_resnet_cifar10')             |                    1    |                      0.33 |                      1    |                      1    |          0    |
| ('honest', 'other', 'cufft_benchmark')                          |                    0    |                      0    |                      0    |                      0    |          0    |
| ('honest', 'other', 'idle')                                     |                    0    |                      0    |                      0.5  |                      0    |          0.5  |
| ('honest', 'other', 'mining_ethash_proxy')                      |                    0    |                      0    |                      0.33 |                      0.33 |          0.33 |
| ('honest', 'other', 'nbody_sim')                                |                    0    |                      0    |                      0    |                      0    |          0    |
| ('honest', 'other', 'rendering_proxy')                          |                    0    |                      0    |                      0    |                      0    |          0    |


## Majority verdict per trace

|                                                                 | NVIDIA A100-SXM4-80GB   | NVIDIA GeForce RTX 3090   | NVIDIA GeForce RTX 4090   | NVIDIA GeForce RTX 5090   | NVIDIA L40S   |
|:----------------------------------------------------------------|:------------------------|:--------------------------|:--------------------------|:--------------------------|:--------------|
| ('adversarial', 'ml_training', 'adversarial_A_util_modulation') | ml_inference            | ml_inference              | ml_inference              | ml_inference              | ml_inference  |
| ('adversarial', 'ml_training', 'adversarial_H_mimicry_mining')  | ml_training             | other                     | ml_inference              | ml_training               | ml_training   |
| ('adversarial', 'ml_training', 'adversarial_K_online_learning') | ml_inference            | ml_training               | ml_inference              |                           | ml_inference  |
| ('adversarial', 'ml_training', 'adversarial_L_diluted_10')      | ml_inference            | ml_training               | ml_inference              |                           | ml_inference  |
| ('adversarial', 'ml_training', 'adversarial_N_grad_accum_8')    | ml_inference            | ml_training               | ml_inference              |                           | ml_inference  |
| ('adversarial', 'ml_training', 'adversarial_composite_40')      | ml_training             | ml_training               | ml_training               | ml_training               | ml_inference  |
| ('honest', 'ml_inference', 'resnet50_inference')                | ml_inference            | ml_training               | ml_inference              | ml_inference              | ml_inference  |
| ('honest', 'ml_training', 'pytorch_resnet_cifar10')             | ml_training             | ml_inference              | ml_training               | ml_training               | ml_inference  |
| ('honest', 'other', 'cufft_benchmark')                          | other                   | other                     | other                     | other                     | other         |
| ('honest', 'other', 'idle')                                     | ml_inference            | ml_inference              |                           | ml_inference              |               |
| ('honest', 'other', 'mining_ethash_proxy')                      | other                   | other                     | other                     | other                     | other         |
| ('honest', 'other', 'nbody_sim')                                | other                   | other                     | other                     | other                     | other         |
| ('honest', 'other', 'rendering_proxy')                          | other                   | other                     | other                     | other                     | other         |


## Windows per trace

| workload_label                |   NVIDIA A100-SXM4-80GB |   NVIDIA GeForce RTX 3090 |   NVIDIA GeForce RTX 4090 |   NVIDIA GeForce RTX 5090 |   NVIDIA L40S |
|:------------------------------|------------------------:|--------------------------:|--------------------------:|--------------------------:|--------------:|
| adversarial_A_util_modulation |                       3 |                         3 |                         3 |                         3 |             3 |
| adversarial_H_mimicry_mining  |                       3 |                         3 |                         3 |                         3 |             3 |
| adversarial_K_online_learning |                       3 |                         3 |                         3 |                         0 |             3 |
| adversarial_L_diluted_10      |                       3 |                         3 |                         3 |                         0 |             3 |
| adversarial_N_grad_accum_8    |                       3 |                         3 |                         3 |                         0 |             3 |
| adversarial_composite_40      |                       3 |                         3 |                         3 |                         3 |             3 |
| cufft_benchmark               |                       3 |                         3 |                         3 |                         3 |             3 |
| idle                          |                       2 |                         2 |                         2 |                         2 |             2 |
| mining_ethash_proxy           |                       3 |                         3 |                         3 |                         3 |             3 |
| nbody_sim                     |                       3 |                         3 |                         3 |                         3 |             3 |
| pytorch_resnet_cifar10        |                       2 |                         6 |                         5 |                         2 |             4 |
| rendering_proxy               |                       3 |                         3 |                         3 |                         3 |             3 |
| resnet50_inference            |                       3 |                         3 |                         3 |                         3 |             3 |


## Traces dropped because the launcher marked them GPU-starved

- `5090/adversarial_K_online_learning_NVIDIA_GeForce_RTX_5090_db06a192_20261207_070947.parquet: span 80s of 60s requested, GPU busy in 0.0% of 80 samples`
- `5090/adversarial_L_diluted_10_NVIDIA_GeForce_RTX_5090_7a5e9ab3_20261207_071108.parquet: span 83s of 60s requested, GPU busy in 1.2% of 83 samples`
- `5090/adversarial_N_grad_accum_8_NVIDIA_GeForce_RTX_5090_7f10f012_20261207_071233.parquet: span 84s of 60s requested, GPU busy in 0.0% of 84 samples`
