import os
import subprocess

from common import BULK_IMPORT_DIR, download_file, start_bulk_import
from core.transcode import ffmpeg_exe

FACES = {
    "einstein1.jpg": "https://upload.wikimedia.org/wikipedia/commons/d/d3/Albert_Einstein_Head.jpg",
    "einstein2.jpg": "https://upload.wikimedia.org/wikipedia/commons/3/3e/Einstein_1921_by_F_Schmutzer_-_restoration.jpg",
    "obama1.jpg": "https://upload.wikimedia.org/wikipedia/commons/8/8d/President_Barack_Obama.jpg",
    "obama2.jpg": "https://upload.wikimedia.org/wikipedia/commons/e/e9/Official_portrait_of_Barack_Obama.jpg"
}

def make_video(img_path, vid_path):
    print(f"Generating video {vid_path}...")
    # Scale and pad to standard size to avoid ffmpeg errors on odd resolutions
    cmd = [
        ffmpeg_exe() or "ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", img_path,
        "-vf", "scale=640:480:force_original_aspect_ratio=decrease,pad=640:480:(ow-iw)/2:(oh-ih)/2",
        "-c:v", "libx264", "-t", "3", "-pix_fmt", "yuv420p", vid_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        print(f"❌ ffmpeg failed: {result.stderr.strip()[-300:]}")
        if os.path.exists(vid_path):
            os.remove(vid_path)
    return result.returncode == 0

def main():
    print("📸 Downloading face images...")
    made = 0
    for filename, url in FACES.items():
        vid_path = os.path.join(BULK_IMPORT_DIR, f"face_test_{os.path.splitext(filename)[0]}.mp4")
        if os.path.exists(vid_path):
            made += 1
            continue
        img_path = os.path.join(BULK_IMPORT_DIR, filename)
        if download_file(url, img_path):
            made += make_video(img_path, vid_path)
            os.remove(img_path)  # Cleanup image, leave only video

    print(f"✅ {made}/{len(FACES)} face test videos ready in {BULK_IMPORT_DIR}")
    if made and start_bulk_import():
        print("Wait for it to finish, then hit /cluster-faces")

if __name__ == "__main__":
    main()
