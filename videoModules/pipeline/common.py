"""Shared by the sample-video scripts: resumable-safe downloads and starting the bulk import."""
import os
import sys
import time

import requests

_module_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _module_root not in sys.path:
    sys.path.insert(0, _module_root)

BULK_IMPORT_DIR = os.path.join(_module_root, "bulk_import")
API_URL = os.getenv("COVE_VIDEO_API", "http://127.0.0.1:8001")
DOCKER_IMPORT_DIR = "/app/videoModules/bulk_import"   # where docker-compose mounts BULK_IMPORT_DIR
os.makedirs(BULK_IMPORT_DIR, exist_ok=True)

# The progress lines use emoji, which a piped Windows console (cp1252) cannot encode.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def download_file(url, filepath, attempts=4):
    """Download to <file>.part and rename when complete, so a failure never leaves a broken file behind."""
    name = os.path.basename(filepath)
    if os.path.exists(filepath):
        print(f"✅ {name} already exists.")
        return True
    part = filepath + ".part"
    for attempt in range(1, attempts + 1):
        print(f"⬇️ Downloading {name}...")
        try:
            with requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=60) as response:
                if response.status_code == 429 and attempt < attempts:   # rate limited: wait as asked, then retry
                    wait = response.headers.get("Retry-After", "")
                    time.sleep(min(60, int(wait) if wait.isdigit() else 5 * attempt))
                    continue
                response.raise_for_status()
                expected = int(response.headers.get("Content-Length", 0))
                with open(part, "wb") as f:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        f.write(chunk)
            if expected and os.path.getsize(part) != expected:
                raise IOError("incomplete download")
            os.replace(part, filepath)
            print(f"✅ Saved {name}")
            return True
        except requests.HTTPError as exc:
            print(f"❌ Failed to download {url}: {exc}")
            break
        except Exception as exc:
            print(f"⚠️ {name}: attempt {attempt}/{attempts} failed: {exc}")
    if os.path.exists(part):
        os.remove(part)
    return False


def start_bulk_import():
    """Ask the video API to index BULK_IMPORT_DIR, whether it runs natively or in Docker."""
    print("⏳ Triggering Video API Bulk Import...")
    try:
        for directory in (BULK_IMPORT_DIR, DOCKER_IMPORT_DIR):
            response = requests.post(f"{API_URL}/index-bulk", params={"directory_path": directory}, timeout=30)
            if response.status_code == 200 and "error" not in response.json():   # a missing folder is a 200 + "error"
                print("✅ Bulk Import Job Started!")
                return True
        print(f"❌ Failed to start bulk import: {response.text}")
    except requests.RequestException as exc:
        print(f"❌ Could not connect to the Video API at {API_URL}: {exc}")
    return False
