import os
import numpy as np
import json
import time
from tqdm import tqdm
import sys
import os
_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from engines.search_engine import SearchEngine
from engines.vector_storage import VectorStorage
from config.vision_config import CONFIG

def main():
    print("🧠 SEMANTIC RE-INDEXING (Teaching AI to 'Read' your photos)...")
    
    # 1. Load the file list we already found
    if not os.path.exists(CONFIG.paths_file):
        print(f"❌ '{CONFIG.paths_file}' missing. Run production_pipeline.py first.")
        return
        
    with open(CONFIG.paths_file, "r") as f:
        paths = json.load(f)
        
    print(f"   -> Found {len(paths)} images to index.")
    
    # 2. Initialize CLIP (The Semantic Brain)
    searcher = SearchEngine()
    
    # 3. Build a SEPARATE FAISS index for CLIP semantic search
    #    This is distinct from faiss_index.bin which holds face embeddings.
    if os.path.exists(CONFIG.search_index_path):
        print(f"   Note: Overwriting existing search index at {CONFIG.search_index_path}")
        # Delete old index to prevent duplication during re-indexing
        try:
            os.remove(CONFIG.search_index_path)
            os.remove(f"{CONFIG.search_index_path}.paths")
            if os.path.exists(CONFIG.vector_path):
                 os.remove(CONFIG.vector_path)
        except OSError:
            pass

    search_storage = VectorStorage(index_path=CONFIG.search_index_path, vector_path=CONFIG.vector_path)
    
    clip_vectors = []
    valid_paths = []
    
    print(f"   Embedding in batches of {searcher.batch_size}...")

    # Batched inference: the engine decodes images in parallel while the GPU works on the previous batch.
    chunk = max(8, searcher.batch_size * 8)
    with tqdm(total=len(paths), unit="img") as progress:
        for start in range(0, len(paths), chunk):
            part = paths[start:start + chunk]
            # Stored paths are relative to the user data folder (absolute ones are left unchanged by join).
            embeddings = searcher.get_photo_embeddings([os.path.join(CONFIG.user_data_dir, p) for p in part])
            for path, emb in zip(part, embeddings):
                if emb is not None:
                    valid_paths.append(path)
                    clip_vectors.append(emb)
            progress.update(len(part))

    print(f"\n✅ Re-indexing Complete! ({len(clip_vectors)} valid images)")
    
    # 4. Save to FAISS search index
    if clip_vectors:
        vectors = np.array(clip_vectors, dtype="float32")
        search_storage.add(vectors, valid_paths)
        search_storage.save()
        print(f"💾 Saved semantic search index to '{CONFIG.search_index_path}'.")
    
    print("🚀 Semantic Search is now ready. Restart the API to load it.")

if __name__ == "__main__":
    main()