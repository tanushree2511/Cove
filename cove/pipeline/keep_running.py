"""Run a Cove service and start it again if it crashes: keep_running.py <name> <python arguments...>

The web page reconnects by itself, so a crash costs some seconds instead of the rest of the session. What the service
last wrote is added to .logs/crashes.log, because its own log is overwritten at the next start of Cove.
"""
import os
import subprocess
import sys
import time

LOGS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), '.logs')
STARTING = 20               # seconds; a service that ends sooner on its first run cannot start at all
MOST_CRASHES, WINDOW = 5, 300


def record(name, code, logs=LOGS):
    os.makedirs(logs, exist_ok=True)
    tail = b''
    try:
        with open(os.path.join(logs, f'{name}.err.log'), 'rb') as f:
            f.seek(max(0, os.path.getsize(f.name) - 20000))
            tail = f.read()
    except OSError:
        pass
    with open(os.path.join(logs, 'crashes.log'), 'ab') as f:
        f.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} {name} ended with code {code} =====\n'.encode() + tail)


def main(name, arguments, starting=STARTING, logs=LOGS):
    crashes = []
    while True:
        started = time.monotonic()
        code = subprocess.run([sys.executable, *arguments]).returncode
        if code == 0:
            return 0
        now = time.monotonic()
        record(name, code, logs)
        if not crashes and now - started < starting:
            return code
        crashes = [t for t in crashes if now - t < WINDOW] + [now]
        if len(crashes) > MOST_CRASHES:
            return code
        print(f'[Cove] {name} stopped unexpectedly (code {code}); starting it again', file=sys.stderr, flush=True)
        time.sleep(1)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2:]))
