# KnotRail — Research direction screening (2026-12-14)

This is an offline, illustrative research note. It is **not** a live benchmark, a fitted controller, or a claim of novel optimal control. No API calls were made. The live pilot protocol is a proposal and there is no live runner in this package.

## Reproduce

Python 3.12 compatible. Install NumPy and SciPy, then run:

```sh
python -m pip install numpy scipy
python analysis.py
```

The script overwrites `results.json`; stdout can be saved as `run.log`. It uses exact finite-horizon belief recursion for the assumed eight-state model, compares all policies on the same ground-truth transition/observation process, and asserts that the full-model optimum is no worse than the other policies under its own loss. The grid varies three parameters over 27 scenarios. The conditional power simulation uses 5,000 repetitions per design point and seed 20261214, including a beta-binomial sensitivity case. Input prices and token caps are assumptions. A failed request may still be billable; the retry ceiling treats every retry as the more expensive generator request. Account cap, actual provider, token usage, and fees must be checked before live use.

`pilot_protocol.json` is a draft to implement in the existing KnotRail repository. Freeze the task generator, signature labels, prompts, provider settings, and analysis before any test calls. Smoke tests must not use test items; independently sampled responses must not be retrieved from a response cache. Single-step branches do not identify the full latent-state model and cannot be stitched into arbitrary counterfactual trajectories.

The report's cost figures are conditional (not billed usage); results are exact under assumed model parameters, or Monte Carlo power estimates, not real model results. No license or private data changes were made to the user's repository.
