/**
 * Global application state managed with Zustand.
 * Sliced state structure with optimized setters to prevent unnecessary rerenders.
 */
import { create } from 'zustand';

export const useAppStore = create((set, get) => ({
  images: [],
  videos: [],
  clusters: [],
  searchResults: [],
  searchQuery: '',
  sidebarCollapsed: false,
  selectedImages: new Set(),
  visibleIds: [],
  activeView: 'library',
  activeMediaModal: null, // { type: 'photo' | 'video', item: Object, list?: Object[] } | null
  selectedPersonFilter: null, // { id: string, name: string } | null
  libraryFilter: 'all', // 'all' | 'photos' | 'videos'
  theme: 'dark',

  indexingStatus: {
    isIndexing: false,
    stage: 'idle',
    progress: 0,
    processed: 0,
    total: 0,
  },
  videoIndexingStatus: {
    status: 'idle',
    current: 0,
    total: 0,
    message: '',
  },
  uploadState: {
    isUploading: false,
    isCompleted: false,
    totalFiles: 0,
    currentFileIndex: 0,
    fileName: '',
    mediaType: 'photo', // 'photo' | 'video'
    progress: 0,
    bytesUploaded: 0,
    totalBytes: 0,
    error: null,
  },
  systemStats: {
    gpuAvailable: false,
    poolSize: 0,
    totalImages: 0,
    totalPeople: 0,
  },

  // Which Cove services do not answer right now
  unreachable: { photos: false, videos: false },
  setUnreachable: (service, down) =>
    set((s) => (s.unreachable[service] === down ? s : { unreachable: { ...s.unreachable, [service]: down } })),

  setVideoIndexingStatus: (videoIndexingStatus) => set({ videoIndexingStatus }),

  // --- Upload State Management ---
  setUploadState: (partial) =>
    set((s) => ({ uploadState: { ...s.uploadState, ...partial } })),
  resetUploadState: () =>
    set({
      uploadState: {
        isUploading: false,
        isCompleted: false,
        totalFiles: 0,
        currentFileIndex: 0,
        fileName: '',
        mediaType: 'photo',
        progress: 0,
        bytesUploaded: 0,
        totalBytes: 0,
        error: null,
      },
    }),

  // --- Core Actions ---
  setImages: (images) => set({ images }),
  setVideos: (videos) => set({ videos }),
  setClusters: (clusters) => set({ clusters }),
  setSearchResults: (results) => set({ searchResults: results }),
  setSearchQuery: (query) => set({ searchQuery: query }),
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
  setSidebarCollapsed: (collapsed) => set({ sidebarCollapsed: collapsed }),
  setActiveView: (view) => set({ activeView: view }),

  // --- Selection Management ---
  selectImage: (id) => set({ selectedImages: new Set([id]) }),
  toggleImageSelection: (id) => {
    const selected = new Set(get().selectedImages);
    if (selected.has(id)) {
      selected.delete(id);
    } else {
      selected.add(id);
    }
    set({ selectedImages: selected });
  },
  // The ids of the items the current page shows. Only those can be selected: deleting must never touch hidden items.
  setVisibleIds: (visibleIds) =>
    set((s) => {
      if (s.selectedImages.size === 0) return { visibleIds };
      const visible = new Set(visibleIds);
      const kept = [...s.selectedImages].filter((id) => visible.has(id));
      return kept.length === s.selectedImages.size ? { visibleIds } : { visibleIds, selectedImages: new Set(kept) };
    }),
  selectAllImages: () => set({ selectedImages: new Set(get().visibleIds) }),
  clearSelection: () => set({ selectedImages: new Set() }),

  setLibraryFilter: (filter) => set({ libraryFilter: filter }),

  removeVideoById: (id) => {
    const stays = (v) => v.id !== id && v.path !== id;
    set((s) => ({ videos: s.videos.filter(stays), searchResults: s.searchResults.filter(stays) }));
  },

  deleteSelectedMedia: (deletedImageIds = new Set(), deletedVideoIds = new Set()) => {
    const { images, videos, selectedImages } = get();
    const remainingImages = images.filter((img) => !deletedImageIds.has(img.id) && !deletedImageIds.has(img.path));
    const remainingVideos = videos.filter((vid) => !deletedVideoIds.has(vid.id) && !deletedVideoIds.has(vid.path));
    const nextSelected = new Set(selectedImages);
    deletedImageIds.forEach((id) => nextSelected.delete(id));
    deletedVideoIds.forEach((id) => nextSelected.delete(id));
    const searchResults = get().searchResults.filter((item) =>
      ![deletedImageIds, deletedVideoIds].some((ids) => ids.has(item.id) || ids.has(item.path)));
    set({ images: remainingImages, videos: remainingVideos, searchResults, selectedImages: nextSelected });
  },

  // --- Media Lightbox Modal ---
  // `list`: the photos the previous/next arrows go through (default: the whole library)
  openMediaModal: (type, item, list) => set({ activeMediaModal: { type, item, list } }),
  closeMediaModal: () => set({ activeMediaModal: null }),

  // --- Person Filter ---
  // A person opens with both their photos and videos, whichever tab was used last
  setPersonFilter: (person) =>
    set({ selectedPersonFilter: person, activeView: 'library', ...(person ? { libraryFilter: 'all' } : {}) }),

  // --- Theme Management ---
  setTheme: (theme) => {
    set({ theme });
    try { localStorage.setItem('cove-theme', theme); } catch { /* storage is blocked: just not remembered */ }
    if (theme === 'light') {
      document.documentElement.classList.add('light-theme', 'light');
      document.documentElement.classList.remove('dark');
    } else {
      document.documentElement.classList.remove('light-theme', 'light');
      document.documentElement.classList.add('dark');
    }
  },
  toggleTheme: () => {
    const nextTheme = get().theme === 'dark' ? 'light' : 'dark';
    get().setTheme(nextTheme);
  },

  // --- Indexing & System Status ---
  // Accepts a plain object (partial update). Do NOT pass a function here.
  setIndexingStatus: (partialStatus) =>
    set((s) => ({
      indexingStatus: {
        ...s.indexingStatus,
        ...partialStatus,
        isIndexing: partialStatus.status ? partialStatus.status === 'running' : (partialStatus.isIndexing ?? s.indexingStatus.isIndexing),
      },
    })),
  setSystemStats: (partialStats) =>
    set((s) => ({ systemStats: { ...s.systemStats, ...partialStats } })),
}));

// The theme chosen last time
try {
  if (localStorage.getItem('cove-theme') === 'light') useAppStore.getState().setTheme('light');
} catch { /* storage is blocked */ }
