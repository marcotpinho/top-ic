# Chao benchmark provenance

The verified original Chao TOP set 4 is in `official/ChaoTOP4.zip` and `official/set4/`, downloaded from `https://www.mech.kuleuven.be/en/mim/op/instances/ChaoTOP4`. The official format defines the vertex count, agent count and per-agent geometric budget, with the first and last rows as distinct endpoints and Euclidean distances without rounding. Campaign selection and hashes are recorded by `scripts/campaign_prepare.py`.

The earlier local files `1.txt`–`5.txt` below are **unverified legacy probes**, not verified original Chao instances. Their headers disagree with their vertex counts; do not use them as Chao benchmark evidence. Earlier attribution was incorrect.

The five text instances were copied from the local TOP-CC checkout at `/Users/marcotuliopin/Projects/top-cc-comparison-20261116/maps`. Hashes and format details are in [provenance.json](provenance.json). The first zero-reward row is the depot and the final zero-reward row is the destination; intervening rows are tasks.

The original `tmax` is a distance budget in the Chao format. Convert an instance explicitly to the TOP-ICC schema with:

```sh
.venv/bin/python scripts/prepare_chao.py benchmarks/chao/1.txt maps/chao/1.json --velocity 3 --acceleration 1.5
```
