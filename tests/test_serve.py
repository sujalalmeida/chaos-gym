"""Exercise the installed commands against a real loopback server."""

import json
import socket
import subprocess
import time
from urllib.error import URLError
from urllib.request import urlopen


def test_refund_comparison_over_http(tmp_path):
    def cli(*args):
        return json.loads(subprocess.check_output(["chaosgym", *args, "--json"], cwd=tmp_path))

    unsafe, protected = cli("demo", "refund")
    before, after = unsafe["run_id"], protected["run_id"]
    expected = cli("compare", before, after)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/compare?before={before}&after={after}"
    with subprocess.Popen(["chaosgym", "serve", "--port", str(port)], cwd=tmp_path) as server:
        try:
            deadline = time.monotonic() + 10
            while True:
                try:
                    with urlopen(url, timeout=2) as response:
                        assert json.load(response) == expected
                    break
                except URLError:
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.1)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
