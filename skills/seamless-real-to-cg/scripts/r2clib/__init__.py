"""Real video -> CG -> real video. The commands are in r2c.py."""
import os

# The work is shared between threads and processes of our own. If the matrix library also starts threads inside each of them, they
# fight for the same cores and everything gets several times slower. Some versions of OpenBLAS even hang then, when a part has more
# than 100,000 corners (seen with numpy 1.24 and 2.4). So it gets one thread, whatever the computer is set to. This has to happen
# before numpy is loaded. BEFORE: how it was, for the programs we start.
BEFORE = {v: os.environ.get(v) for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")}
os.environ.update({v: "1" for v in BEFORE})
