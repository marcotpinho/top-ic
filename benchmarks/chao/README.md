# Chao benchmark files

The five text instances were copied from the local TOP-CC checkout at `/Users/marcotuliopin/Projects/top-cc-comparison-20261116/maps`. Hashes and format details are in [provenance.json](provenance.json). The first zero-reward row is the depot and the final zero-reward row is the destination; intervening rows are tasks.

The original `tmax` is a distance budget in the Chao format. Convert an instance explicitly to the TOP-ICC schema with:

```sh
.venv/bin/python scripts/prepare_chao.py benchmarks/chao/1.txt maps/chao/1.json --velocity 3 --acceleration 1.5
```
