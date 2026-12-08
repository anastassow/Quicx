"""run_client_tests.py: start a fresh quicxd, run the libquicx tests against it, stop it.

    run_client_tests.py DAEMON TEST_BINARY [PORT]
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "e2e"))
from qwire import Daemon  # noqa

daemon, binary = sys.argv[1], sys.argv[2]
port = int(sys.argv[3]) if len(sys.argv) > 3 else 16392

d = Daemon(daemon, port)
try:
    rc = subprocess.run([binary, str(port)], timeout=300).returncode
finally:
    d.stop()
sys.exit(rc)
