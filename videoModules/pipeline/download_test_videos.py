import os

from common import BULK_IMPORT_DIR, download_file, start_bulk_import

# Short, varied test clips
VIDEOS = {
    "nature_jellyfish.mp4": "https://test-videos.co.uk/vids/jellyfish/mp4/h264/360/Jellyfish_360_10s_1MB.mp4",
    "animation_sintel.mp4": "https://test-videos.co.uk/vids/sintel/mp4/h264/360/Sintel_360_10s_1MB.mp4",
    "cartoon_bunny.mp4": "https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/360/Big_Buck_Bunny_360_10s_1MB.mp4"
}

def main():
    print("🎬 Setting up Video Module Test Dataset...")
    ready = sum(download_file(url, os.path.join(BULK_IMPORT_DIR, name)) for name, url in VIDEOS.items())
    print(f"\n🚀 {ready}/{len(VIDEOS)} videos ready in {BULK_IMPORT_DIR}")
    if ready:
        start_bulk_import()

if __name__ == "__main__":
    main()
