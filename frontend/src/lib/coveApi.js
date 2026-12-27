/**
 * Cove API — real client for the Cove FastAPI backend.
 * Reached via the nginx (or Vite dev) reverse proxy at /api/cove (or, in the desktop app, straight at the bundled
 * backend on 127.0.0.1:8000), so no
 * base-URL env var or CORS setup is needed.
 */
import { localDate } from '@/lib/localDate';
const isTauri = typeof window !== 'undefined' && Boolean(
  window.__TAURI__ ||
  window.__TAURI_INTERNALS__ ||
  window.location.protocol === 'tauri:' ||
  window.location.hostname === 'tauri.localhost' ||
  window.location.origin.includes('tauri') ||
  (window.location.protocol === 'http:' && !window.location.port) ||
  (window.location.protocol === 'https:' && !window.location.port)
);
const BASE = isTauri ? 'http://127.0.0.1:8000' : '/api/cove';

function mediaUrl(path) {
  return `${BASE}/media/${path}`;
}

function mtimeToDate(mtime) {
  if (!mtime) return undefined;
  return localDate(new Date(mtime * 1000));
}

function mapImage(img) {
  return {
    id: img.path,
    path: img.path,
    src: mediaUrl(img.path),
    thumbnail: mediaUrl(img.path),
    date: mtimeToDate(img.mtime),
    tags: [],
  };
}

/** Fetch one page of images from the library */
export async function fetchImages(page = 0, pageSize = 1000) {
  const res = await fetch(`${BASE}/images?offset=${page * pageSize}&limit=${pageSize}`);
  if (!res.ok) throw new Error('Failed to fetch images');
  const data = await res.json();
  return data.images.map(mapImage);
}

/**
 * Fetch the WHOLE library. The server pages its results, and the UI used to ask for page 0 only - so a library
 * with more than 1,000 photos silently showed just the first 1,000. Keep asking until everything has arrived.
 */
export async function fetchAllImages(pageSize = 1000) {
  const all = [];
  for (let page = 0; ; page++) {
    const res = await fetch(`${BASE}/images?offset=${page * pageSize}&limit=${pageSize}`);
    if (!res.ok) throw new Error('Failed to fetch images');
    const data = await res.json();
    all.push(...data.images.map(mapImage));
    if (data.images.length < pageSize || all.length >= (data.total ?? Infinity)) break;
  }
  return all;
}

/** Fetch face clusters (people) */
export async function fetchClusters(offset = 0, limit = 200) {
  const res = await fetch(`${BASE}/people?offset=${offset}&limit=${limit}`);
  if (!res.ok) throw new Error('Failed to fetch people');
  const data = await res.json();
  const rawPeople = data.people ?? [];
  const people = rawPeople.map((p) => {
    const thumbPath = p.preview_photo || (p.photos && p.photos[0]);
    const thumbUrl = thumbPath ? mediaUrl(thumbPath) : undefined;
    return {
      id: p.id,
      name: p.name,
      thumbnail: thumbUrl,
      previewUrl: thumbUrl,
      count: p.photo_count ?? (p.photos ? p.photos.length : 0),
      imageCount: p.photo_count ?? (p.photos ? p.photos.length : 0),
      confidence: 1,
    };
  });
  return {
    total: data.total ?? people.length,
    people,
  };
}

/** Fetch live photo paths for a specific person cluster */
export async function fetchPersonPhotos(personId, offset = 0, limit = 1000) {
  const res = await fetch(`${BASE}/people/${personId}/photos?offset=${offset}&limit=${limit}`);
  if (!res.ok) throw new Error('Failed to fetch person photos');
  const data = await res.json();
  return {
    total: data.total ?? 0,
    photos: data.photos ?? [],
  };
}

/** Rename a person in the backend database */
export async function renamePerson(personId, newName) {
  const res = await fetch(`${BASE}/people/${personId}/rename`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: newName }),
  });
  if (!res.ok) throw new Error('Failed to rename person');
  return res.json();
}

/** Perform semantic search using CLIP embeddings -> { items, weak, problem }.
 *  weak: Cove is not sure that these show it; problem: 'nonsense' | 'language' - it cannot be searched for */
export async function searchImages(query, limit = 40, threshold = 0.15) {
  if (!query?.trim()) return { items: [] };
  const res = await fetch(`${BASE}/search/text`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: query, limit, threshold }),
  });
  if (!res.ok) throw new Error('Search failed');
  const data = await res.json();
  const items = data.results.map((r) => ({
    id: r.path,
    path: r.path,
    src: mediaUrl(r.path),
    thumbnail: mediaUrl(r.path),
    tags: [],
    score: r.score,
    similarity: r.score,
  }));
  return { items, weak: !!data.weak, problem: data.problem };
}

/** Get current indexing job status */
export async function getIndexingStatus() {
  const res = await fetch(`${BASE}/index/status`);
  if (!res.ok) throw new Error('Failed to fetch indexing status');
  const data = await res.json();
  return {
    isIndexing: data.status === 'running',
    status: data.status,
    stage: data.stage,
    progress: data.progress,
    processed: data.processed,
    total: data.total,
    message: data.message,
  };
}

/** Trigger a full indexing run (scan -> detect -> embed -> cluster) */
export async function startIndexing() {
  const res = await fetch(`${BASE}/index/start`, { method: 'POST' });
  if (!res.ok) throw new Error('Failed to start photo indexing');
  return res.json();
}

/** Permanently delete images (removes the file, embeddings, and people-DB references) */
export async function deleteImages(paths) {
  const res = await fetch(`${BASE}/images/delete`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ paths }),
  });
  if (!res.ok) throw new Error('Delete failed');
  return res.json();
}

/** Upload new images into the library with real-time per-file progress */
export async function uploadImages(fileList, onProgress) {
  const files = Array.from(fileList);
  const totalFiles = files.length;
  const totalBytes = files.reduce((acc, f) => acc + f.size, 0);

  const BATCH_SIZE = 50; // Keep batches under Starlette max_files limit
  let loadedBytesSoFar = 0;
  let totalSaved = [];
  const totalRejected = [];
  let indexingStarted = false;

  for (let i = 0; i < files.length; i += BATCH_SIZE) {
    const chunk = files.slice(i, i + BATCH_SIZE);
    const chunkBytes = chunk.reduce((acc, f) => acc + f.size, 0);
    const form = new FormData();
    chunk.forEach((file) => form.append('files', file));

    await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${BASE}/upload`);

      if (onProgress) {
        xhr.upload.addEventListener('progress', (e) => {
          if (e.lengthComputable) {
            const currentTotalLoaded = loadedBytesSoFar + e.loaded;
            const percent = totalBytes > 0 ? (currentTotalLoaded / totalBytes) * 100 : 50;
            const currentFileIdx = Math.min(
              totalFiles,
              Math.max(1, Math.round((currentTotalLoaded / totalBytes) * totalFiles))
            );
            onProgress({
              percent: Math.min(99, percent),
              loaded: currentTotalLoaded,
              total: totalBytes,
              fileIndex: currentFileIdx,
              totalFiles,
              fileName: chunk[0]?.name || '',
            });
          }
        });
      }

      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            const data = JSON.parse(xhr.responseText);
            if (data.saved) totalSaved.push(...data.saved);
            if (data.rejected) totalRejected.push(...data.rejected);
            if (data.indexing_started) indexingStarted = true;
          } catch {
            // fallback
          }
          loadedBytesSoFar += chunkBytes;
          resolve();
        } else {
          reject(new Error(`Upload failed (${xhr.status}): ${xhr.responseText || 'Server error'}`));
        }
      };

      xhr.onerror = () => reject(new Error('Network connection to backend failed (check 127.0.0.1:8000)'));
      xhr.send(form);
    });
  }

  if (onProgress) {
    onProgress({
      percent: 100,
      loaded: totalBytes,
      total: totalBytes,
      fileIndex: totalFiles,
      totalFiles,
      fileName: files[files.length - 1]?.name || '',
    });
  }

  return { saved: totalSaved, rejected: totalRejected, count: totalSaved.length, indexing_started: indexingStarted };
}

/** Real system stats (GPU availability, worker pool, library size) — no fabricated metrics */
export async function getSystemStats() {
  const [health, imagesPage, people] = await Promise.all([
    fetch(`${BASE}/health`).then((r) => r.json()),
    fetch(`${BASE}/images?limit=1`).then((r) => r.json()),
    fetchClusters(0, 1),   // just fetch 1 person to get total count cheaply
  ]);
  return {
    gpuAvailable: !!health?.models?.gpu_enabled,
    poolSize: health?.models?.pool_size ?? 0,
    totalImages: imagesPage?.total ?? 0,
    totalPeople: people.total ?? 0,
  };
}

/** Tell the user what an import did, including files that were refused. */
export function describeImport(total, rejected = []) {
  const done = total - rejected.length;
  const imported = `Imported ${done} item${done !== 1 ? 's' : ''}`;
  if (rejected.length === 0) return { ok: true, message: imported };
  const names = rejected.slice(0, 3).map((r) => `${r.name} (${r.reason})`).join(', ');
  const more = rejected.length > 3 ? ` and ${rejected.length - 3} more` : '';
  return { ok: false, message: `${done > 0 ? `${imported}. ` : ''}Not imported: ${names}${more}` };
}
