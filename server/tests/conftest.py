import os
import tempfile

# Before anything imports history: tests must never touch the real one.
os.environ["SINGEASY_HISTORY"] = tempfile.mkdtemp(prefix="singeasy-test-")
