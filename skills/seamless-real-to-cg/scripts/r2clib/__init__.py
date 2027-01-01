"""Real video -> CG -> real video. The commands are in r2c.py."""
import os

# The work is shared between threads and processes of our own. If the matrix library also starts threads inside each of them, they
# fight for the same cores and everything gets several times slower. This has to be set before numpy is loaded.
ONE_THREAD = [v for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS") if v not in os.environ]
os.environ.update({v: "1" for v in ONE_THREAD})
