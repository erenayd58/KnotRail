# Recovery-policy experiments (offline)

> Exact expectations under assumed models (E1-E3) and averages over simulated
> calibration datasets (E4). **These are not LLM results.**

Provenance: `{"knotrail_version": "0.1.0", "git_sha": "1f1d3792e76609b10cc5c9839a76ce139382d6ab", "python": "3.13.2", "numpy": "2.5.5", "budget": 6, "loss": {"wrong": 10.0, "abstain": 2.0, "unit": 0.1}, "kind": "exact model computation (E1-E3) and simulated estimation (E4); no LLM calls", "created_unix": 1797249562}`

## E1 Reproduction of the 14 December note

Max absolute difference from the note's results.json: 8.88e-16.
Latent vs history-independent optimum on the 27-scenario grid: gain in 6 scenarios, median 0.000, mean 0.0070, max 0.078 loss units; in 6 of those the latent policy accepts more wrong answers.

| policy | correct | wrong | abstain | cost | loss |
|---|---|---|---|---|---|
| full | 0.8467 | 0.0220 | 0.1312 | 4.775 | 0.9602 |
| iid | 0.8467 | 0.0220 | 0.1312 | 4.775 | 0.9602 |
| same | 0.5450 | 0.1344 | 0.3205 | 3.945 | 2.3798 |
| diverse | 0.8589 | 0.0427 | 0.0985 | 3.943 | 1.0180 |
| check | 0.1213 | 0.3333 | 0.5453 | 4.346 | 4.8584 |

## E2 Against the best simple policy

Latent controller better than the best simple policy in 6/27 scenarios; median gain 0.0000, max 0.0778.
Best simple policy per scenario: {'projection': 27, 'tuned_rule': 0, 'fixed_same': 0, 'fixed_diverse': 0, 'fixed_check': 0, 'escalate_0': 0, 'escalate_1': 0, 'escalate_2': 0}.

Component comparison (latent minus baseline; *dominates* = no worse in correct, wrong, abstain and cost, better in one):
vs projection {'identical': 21, 'more_wrong_tradeoff': 6}; vs best simple {'identical': 21, 'more_wrong_tradeoff': 6}.

Scenarios where the latent loss is lower than the projection's:

| pi | blind | rho | class | d correct | d wrong | d abstain | d cost | d loss |
|---|---|---|---|---|---|---|---|---|
| 0.15 | 0.45 | 0.6 | more_wrong_tradeoff | +0.0185 | +0.0019 | -0.0204 | -0.065 | -0.0281 |
| 0.35 | 0.1 | 0.95 | more_wrong_tradeoff | +0.0046 | +0.0018 | -0.0063 | -0.054 | -0.0005 |
| 0.35 | 0.45 | 0.6 | more_wrong_tradeoff | +0.0516 | +0.0069 | -0.0585 | +0.121 | -0.0363 |
| 0.6 | 0.45 | 0.6 | more_wrong_tradeoff | +0.0707 | +0.0141 | -0.0848 | -0.496 | -0.0778 |
| 0.6 | 0.45 | 0.8 | more_wrong_tradeoff | +0.0068 | +0.0068 | -0.0136 | -0.641 | -0.0233 |
| 0.6 | 0.45 | 0.95 | more_wrong_tradeoff | +0.0068 | +0.0068 | -0.0136 | -0.641 | -0.0233 |

Loss-weight sensitivity (both controllers re-solved; abstention weight 2, cost 0.1):

| wrong weight | scenarios with gain | of which more wrong | max gain | classes | latent wrong / abstain | projection wrong / abstain |
|---|---|---|---|---|---|---|
| 5 | 17 | 17 | 0.0427 | {'more_wrong_tradeoff': 17, 'identical': 10} | 0.0460 / 0.0952 | 0.0324 / 0.1102 |
| 10 | 6 | 6 | 0.0778 | {'identical': 21, 'more_wrong_tradeoff': 6} | 0.0248 / 0.1222 | 0.0234 / 0.1295 |
| 25 | 19 | 9 | 0.1173 | {'other_tradeoff': 10, 'more_wrong_tradeoff': 9, 'identical': 8} | 0.0143 / 0.2115 | 0.0150 / 0.2198 |
| 50 | 21 | 1 | 0.3833 | {'other_tradeoff': 20, 'identical': 6, 'more_wrong_tradeoff': 1} | 0.0056 / 0.3695 | 0.0100 / 0.3012 |

## E3 Verifier verdict locking (sigma) and persistence-blindness coupling

Base scenario pi=0.60, blind=0.45, rho=0.60. Each cell: correct / wrong / abstain / cost (loss).

| sigma | coupling | latent | projection | fixed_check | note controller (unaware) | best simple |
|---|---|---|---|---|---|---|
| 0.0 | 0.0 | 0.825 / 0.044 / 0.131 / 4.86 (1.187) | 0.754 / 0.030 / 0.216 / 5.35 (1.265) | 0.088 / 0.449 / 0.463 / 4.01 (5.818) | 0.825 / 0.044 / 0.131 / 4.86 (1.187) | projection |
| 0.0 | 0.5 | 0.817 / 0.058 / 0.124 / 4.85 (1.315) | 0.752 / 0.041 / 0.206 / 5.37 (1.363) | 0.082 / 0.525 / 0.393 / 3.71 (6.407) | 0.817 / 0.058 / 0.124 / 4.85 (1.315) | projection |
| 0.0 | 0.9 | 0.786 / 0.051 / 0.163 / 5.46 (1.381) | 0.751 / 0.047 / 0.201 / 5.39 (1.416) | 0.079 / 0.565 / 0.356 / 3.54 (6.719) | 0.814 / 0.066 / 0.121 / 4.84 (1.382) | projection |
| 0.5 | 0.0 | 0.824 / 0.058 / 0.118 / 4.76 (1.289) | 0.824 / 0.058 / 0.118 / 4.76 (1.289) | 0.044 / 0.225 / 0.732 / 5.01 (4.209) | 0.824 / 0.058 / 0.118 / 4.76 (1.289) | projection |
| 0.5 | 0.5 | 0.816 / 0.074 / 0.110 / 4.74 (1.433) | 0.816 / 0.074 / 0.110 / 4.74 (1.433) | 0.041 / 0.263 / 0.696 / 4.85 (4.503) | 0.816 / 0.074 / 0.110 / 4.74 (1.433) | projection |
| 0.5 | 0.9 | 0.725 / 0.051 / 0.225 / 5.30 (1.485) | 0.812 / 0.083 / 0.105 / 4.73 (1.510) | 0.040 / 0.283 / 0.678 / 4.77 (4.659) | 0.812 / 0.083 / 0.105 / 4.73 (1.510) | projection |
| 0.9 | 0.0 | 0.824 / 0.071 / 0.105 / 3.98 (1.323) | 0.736 / 0.035 / 0.229 / 5.33 (1.343) | 0.009 / 0.045 / 0.946 / 5.80 (2.922) | 0.824 / 0.069 / 0.107 / 4.68 (1.370) | tuned_rule |
| 0.9 | 0.5 | 0.729 / 0.045 / 0.226 / 5.31 (1.436) | 0.729 / 0.045 / 0.226 / 5.31 (1.436) | 0.008 / 0.053 / 0.939 / 5.77 (2.981) | 0.815 / 0.087 / 0.098 / 4.65 (1.528) | projection |
| 0.9 | 0.9 | 0.725 / 0.051 / 0.225 / 5.30 (1.485) | 0.725 / 0.051 / 0.225 / 5.30 (1.485) | 0.008 / 0.057 / 0.936 / 5.75 (3.012) | 0.811 / 0.096 / 0.093 / 4.63 (1.613) | projection |

## E4 Learning the parameters from calibration episodes

Means over 20 simulated calibration sets per size; each cell: correct / wrong / abstain / cost (loss). MAP strength 10.

**note_example** — oracle latent 0.847 / 0.022 / 0.131 / 4.77 (0.960); oracle projection 0.847 / 0.022 / 0.131 / 4.77 (0.960)

| episodes | latent EM | latent MAP | latent if BIC | projection | tuned rule | BIC chose latent | EM gain vs projection (mean, share > 0) |
|---|---|---|---|---|---|---|---|
| 25 | 0.760 / 0.064 / 0.176 / 4.29 (1.423) | 0.773 / 0.036 / 0.191 / 4.71 (1.215) | 0.771 / 0.035 / 0.193 / 4.81 (1.222) | 0.771 / 0.035 / 0.193 / 4.81 (1.222) | 0.827 / 0.052 / 0.121 / 3.94 (1.154) | 0.00 | -0.2009, 0.25 |
| 100 | 0.838 / 0.026 / 0.136 / 4.66 (0.998) | 0.840 / 0.023 / 0.137 / 4.77 (0.982) | 0.817 / 0.028 / 0.155 / 4.77 (1.062) | 0.817 / 0.028 / 0.155 / 4.77 (1.062) | 0.859 / 0.043 / 0.098 / 3.94 (1.018) | 0.00 | +0.0640, 0.10 |
| 400 | 0.848 / 0.023 / 0.129 / 4.78 (0.962) | 0.848 / 0.022 / 0.130 / 4.77 (0.962) | 0.848 / 0.023 / 0.129 / 4.78 (0.962) | 0.847 / 0.022 / 0.131 / 4.77 (0.961) | 0.859 / 0.043 / 0.098 / 3.94 (1.018) | 0.85 | -0.0012, 0.00 |
| 1600 | 0.847 / 0.022 / 0.131 / 4.77 (0.960) | 0.847 / 0.022 / 0.131 / 4.77 (0.960) | 0.847 / 0.022 / 0.131 / 4.77 (0.960) | 0.847 / 0.022 / 0.131 / 4.77 (0.960) | 0.859 / 0.043 / 0.098 / 3.94 (1.018) | 1.00 | +0.0000, 0.00 |

**max_grid_gain** — oracle latent 0.825 / 0.044 / 0.131 / 4.86 (1.187); oracle projection 0.754 / 0.030 / 0.216 / 5.35 (1.265)

| episodes | latent EM | latent MAP | latent if BIC | projection | tuned rule | BIC chose latent | EM gain vs projection (mean, share > 0) |
|---|---|---|---|---|---|---|---|
| 25 | 0.723 / 0.047 / 0.231 / 4.63 (1.389) | 0.777 / 0.051 / 0.173 / 4.90 (1.342) | 0.766 / 0.049 / 0.185 / 4.88 (1.347) | 0.766 / 0.049 / 0.185 / 4.88 (1.347) | 0.808 / 0.085 / 0.108 / 3.86 (1.448) | 0.00 | -0.0423, 0.45 |
| 100 | 0.778 / 0.046 / 0.176 / 4.72 (1.284) | 0.787 / 0.045 / 0.168 / 4.88 (1.271) | 0.780 / 0.042 / 0.178 / 5.00 (1.276) | 0.780 / 0.042 / 0.178 / 5.00 (1.276) | 0.820 / 0.075 / 0.106 / 3.95 (1.354) | 0.00 | -0.0082, 0.30 |
| 400 | 0.803 / 0.041 / 0.157 / 4.87 (1.207) | 0.812 / 0.042 / 0.146 / 4.90 (1.199) | 0.793 / 0.039 / 0.167 / 4.91 (1.220) | 0.781 / 0.037 / 0.182 / 5.04 (1.236) | 0.824 / 0.071 / 0.105 / 3.98 (1.323) | 0.50 | +0.0293, 0.55 |
| 1600 | 0.824 / 0.044 / 0.132 / 4.86 (1.188) | 0.824 / 0.044 / 0.132 / 4.86 (1.188) | 0.824 / 0.044 / 0.132 / 4.86 (1.188) | 0.780 / 0.036 / 0.184 / 5.05 (1.232) | 0.824 / 0.071 / 0.105 / 3.98 (1.323) | 1.00 | +0.0443, 0.70 |

**no_latent_structure** — oracle latent 0.941 / 0.014 / 0.045 / 3.91 (0.618); oracle projection 0.941 / 0.014 / 0.045 / 3.91 (0.618)

| episodes | latent EM | latent MAP | latent if BIC | projection | tuned rule | BIC chose latent | EM gain vs projection (mean, share > 0) |
|---|---|---|---|---|---|---|---|
| 25 | 0.873 / 0.068 / 0.059 / 3.30 (1.127) | 0.910 / 0.037 / 0.053 / 3.63 (0.842) | 0.910 / 0.037 / 0.053 / 3.63 (0.842) | 0.910 / 0.037 / 0.053 / 3.63 (0.842) | 0.912 / 0.047 / 0.041 / 3.11 (0.864) | 0.00 | -0.2848, 0.30 |
| 100 | 0.917 / 0.028 / 0.055 / 3.67 (0.754) | 0.932 / 0.020 / 0.048 / 3.79 (0.672) | 0.934 / 0.018 / 0.048 / 3.80 (0.655) | 0.934 / 0.018 / 0.048 / 3.80 (0.655) | 0.918 / 0.048 / 0.034 / 2.99 (0.845) | 0.00 | -0.0987, 0.10 |
| 400 | 0.927 / 0.015 / 0.058 / 3.96 (0.657) | 0.939 / 0.013 / 0.047 / 3.91 (0.621) | 0.939 / 0.014 / 0.047 / 3.91 (0.620) | 0.939 / 0.014 / 0.047 / 3.91 (0.620) | 0.920 / 0.048 / 0.032 / 2.94 (0.838) | 0.00 | -0.0371, 0.05 |
| 1600 | 0.940 / 0.014 / 0.046 / 3.91 (0.626) | 0.939 / 0.014 / 0.047 / 3.91 (0.624) | 0.941 / 0.014 / 0.045 / 3.91 (0.618) | 0.941 / 0.014 / 0.045 / 3.91 (0.618) | 0.928 / 0.049 / 0.022 / 2.72 (0.811) | 0.00 | -0.0073, 0.00 |

