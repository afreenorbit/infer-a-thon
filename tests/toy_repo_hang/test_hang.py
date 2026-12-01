import subprocess
import sys
import time


def test_spawns_child_and_hangs():
    # like a dask worker that outlives the test: holds stdout open
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    time.sleep(120)
