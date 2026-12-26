"""AI Voice Studio backend."""

import os

# NumPy is only a dependency of soundfile here; starting its thread pool would
# add a third of a second to every CLI command.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "0.1.0"
