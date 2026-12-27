import os

from common import BULK_IMPORT_DIR, download_file, start_bulk_import

# The Google sample bucket these came from now returns 403; these are public replacements.
_INTEL = "https://raw.githubusercontent.com/intel-iot-devkit/sample-videos/master"
VIDEOS = {
    "people_detection.mp4": f"{_INTEL}/people-detection.mp4",
    "car_detection.mp4": f"{_INTEL}/car-detection.mp4",
    "face_demographics_walking.mp4": f"{_INTEL}/face-demographics-walking.mp4",
    "tears_of_steel_sci_fi.mp4": "https://archive.org/download/Tears-of-Steel/tears_of_steel_720p.mp4",
}

def main():
    print("🎬 Setting up Real-World Video Dataset...")
    ready = sum(download_file(url, os.path.join(BULK_IMPORT_DIR, name)) for name, url in VIDEOS.items())
    print(f"\n🚀 {ready}/{len(VIDEOS)} videos ready in {BULK_IMPORT_DIR}")
    if ready:
        start_bulk_import()

if __name__ == "__main__":
    main()
