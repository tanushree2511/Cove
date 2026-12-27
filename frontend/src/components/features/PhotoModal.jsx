/**
 * Photo Lightbox Modal — High-quality image lightbox with metadata,
 * keyboard navigation (← → Esc), download, and EXIF details sidebar.
 */
import { useEffect, useCallback, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { X, ChevronLeft, ChevronRight, Download, Camera, MapPin, Tag, Calendar, Info, Trash2, AlertTriangle } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { toast } from 'sonner';
import { deleteImages, fetchClusters, fetchAllImages } from '@/lib/coveApi';
import { downloadUrl, filenameOf } from '@/lib/download';

export function PhotoModal() {
  const activeMediaModal = useAppStore((s) => s.activeMediaModal);
  const closeMediaModal  = useAppStore((s) => s.closeMediaModal);
  const openMediaModal   = useAppStore((s) => s.openMediaModal);
  const library          = useAppStore((s) => s.images);
  const setImages        = useAppStore((s) => s.setImages);
  const setClusters      = useAppStore((s) => s.setClusters);

  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const isPhotoModal = activeMediaModal?.type === 'photo';
  const photo        = activeMediaModal?.item;
  const images       = activeMediaModal?.list ?? library;   // what the arrows go through
  const currentIndex = images.findIndex((img) => img.id === photo?.id);

  // Search results carry no date; the library knows it
  const date = photo?.date ?? library.find((img) => img.path === photo?.path)?.date;

  // Reset confirm state whenever the viewed photo changes
  useEffect(() => {
    setConfirmDelete(false);
  }, [photo?.id]);

  const handlePrev = useCallback(() => {
    if (currentIndex > 0) openMediaModal('photo', images[currentIndex - 1], images);
  }, [currentIndex, images, openMediaModal]);

  const handleNext = useCallback(() => {
    if (currentIndex < images.length - 1) openMediaModal('photo', images[currentIndex + 1], images);
  }, [currentIndex, images, openMediaModal]);

  // Global keyboard handler — only active when modal is open
  useEffect(() => {
    if (!isPhotoModal) return;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape')     closeMediaModal();
      if (e.key === 'ArrowLeft')  handlePrev();
      if (e.key === 'ArrowRight') handleNext();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isPhotoModal, closeMediaModal, handlePrev, handleNext]);

  const handleDownload = () => {
    if (!photo?.src) return;
    const name = filenameOf(photo.path || photo.src);
    downloadUrl(photo.src, name);   // used to be a toast only - nothing was ever downloaded
    toast.success(`Downloading ${name}…`);
  };

  const handleDeleteClick = async () => {
    if (!photo?.path) return;

    if (!confirmDelete) {
      setConfirmDelete(true);
      setTimeout(() => setConfirmDelete(false), 3000);
      return;
    }

    setConfirmDelete(false);
    setDeleting(true);
    try {
      await deleteImages([photo.path]);
      useAppStore.getState().deleteSelectedMedia(new Set([photo.path]));      // also leaves search results
      toast.success('Photo deleted');
      closeMediaModal();
      fetchAllImages().then(setImages);
      fetchClusters().then(setClusters);
    } catch {
      toast.error('Delete failed');
    } finally {
      setDeleting(false);
    }
  };

  return (
    <AnimatePresence>
      {isPhotoModal && photo && (
        <motion.div
          // while it fades out it must not catch clicks meant for the page below
          initial={{ pointerEvents: 'auto' }}
          exit={{ pointerEvents: 'none', transition: { duration: 0 } }}
          role="dialog"
          aria-modal="true"
          aria-label="Photo viewer"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 backdrop-blur-md p-4"
        >
          {/* Backdrop close */}
          <div className="absolute inset-0" onClick={closeMediaModal} />

          <motion.div
            key={photo.id}
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.95 }}
            transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
            className="relative z-10 flex flex-col md:flex-row w-full max-w-5xl h-[85vh] rounded-2xl overflow-hidden bg-card border border-border/80 shadow-2xl"
          >
            {/* ── Image Area ── */}
            <div className="relative flex-1 flex items-center justify-center bg-black/60 overflow-hidden">
              <img
                src={photo.src || photo.thumbnail}
                alt={photo.tags?.join(', ') || 'Photo'}
                className="max-h-full max-w-full object-contain select-none"
              />

              {currentIndex > 0 && (
                <button
                  onClick={handlePrev}
                  aria-label="Previous photo"
                  className="absolute left-3 top-1/2 -translate-y-1/2 flex h-9 w-9 items-center justify-center rounded-full bg-black/40 text-white backdrop-blur-md border border-white/10 hover:bg-black/70 transition-colors"
                >
                  <ChevronLeft size={20} />
                </button>
              )}

              {currentIndex < images.length - 1 && (
                <button
                  onClick={handleNext}
                  aria-label="Next photo"
                  className="absolute right-3 top-1/2 -translate-y-1/2 flex h-9 w-9 items-center justify-center rounded-full bg-black/40 text-white backdrop-blur-md border border-white/10 hover:bg-black/70 transition-colors"
                >
                  <ChevronRight size={20} />
                </button>
              )}

              {/* Counter */}
              {images.length > 1 && (
                <div className="absolute bottom-3 left-1/2 -translate-x-1/2 rounded-full bg-black/50 backdrop-blur-sm border border-white/10 px-3 py-1 text-[11px] text-white/80 mono">
                  {currentIndex + 1} / {images.length}
                </div>
              )}
            </div>

            {/* ── Metadata Sidebar ── */}
            <div className="w-full md:w-80 flex flex-col border-t md:border-t-0 md:border-l border-border bg-card p-5 overflow-y-auto flex-shrink-0">
              {/* Header */}
              <div className="flex items-center justify-between pb-4 border-b border-border mb-4">
                <span className="text-[13px] font-semibold text-foreground flex items-center gap-1.5">
                  <Info size={14} className="text-primary" />
                  Details
                </span>
                <div className="flex items-center gap-1">
                  <button
                    onClick={handleDownload}
                    title="Download"
                    aria-label="Download photo"
                    className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
                  >
                    <Download size={16} />
                  </button>
                  <button
                    onClick={handleDeleteClick}
                    disabled={deleting}
                    title={confirmDelete ? 'Click again to confirm' : 'Delete photo'}
                    aria-label={confirmDelete ? 'Click again to confirm delete' : 'Delete photo'}
                    className={`flex items-center gap-1 rounded-lg p-1.5 text-[11px] font-medium transition-colors disabled:opacity-50 ${
                      confirmDelete
                        ? 'bg-destructive text-destructive-foreground px-2'
                        : 'text-muted-foreground hover:text-destructive hover:bg-destructive/10'
                    }`}
                  >
                    {confirmDelete ? (
                      <>
                        <AlertTriangle size={16} />
                        <span>Confirm?</span>
                      </>
                    ) : (
                      <Trash2 size={16} />
                    )}
                  </button>
                  <button
                    onClick={closeMediaModal}
                    title="Close"
                    aria-label="Close photo viewer"
                    className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
                  >
                    <X size={16} />
                  </button>
                </div>
              </div>

              {/* Properties */}
              <div className="space-y-4 text-[12px]">
                <MetaRow icon={<Calendar size={15} className="text-muted-foreground mt-0.5" />}>
                  <p className="font-medium text-foreground">{date || 'Unknown Date'}</p>
                  <p className="text-[10px] text-muted-foreground">Captured date</p>
                </MetaRow>

                {photo.camera && (
                  <MetaRow icon={<Camera size={15} className="text-muted-foreground mt-0.5" />}>
                    <p className="font-medium text-foreground">{photo.camera}</p>
                    {photo.lens && <p className="text-[10px] text-muted-foreground">{photo.lens}</p>}
                    {(photo.aperture || photo.shutter || photo.iso) && (
                      <p className="text-[10px] mono text-primary/80 mt-0.5">
                        {[photo.aperture, photo.shutter, photo.iso && `ISO ${photo.iso}`]
                          .filter(Boolean)
                          .join(' · ')}
                      </p>
                    )}
                  </MetaRow>
                )}

                {photo.location && (
                  <MetaRow icon={<MapPin size={15} className="text-muted-foreground mt-0.5" />}>
                    <p className="font-medium text-foreground">{photo.location}</p>
                    <p className="text-[10px] text-muted-foreground">Geotagged location</p>
                  </MetaRow>
                )}

                {photo.tags?.length > 0 && (
                  <MetaRow icon={<Tag size={15} className="text-muted-foreground mt-0.5" />}>
                    <p className="text-[11px] font-medium text-foreground mb-1">AI Detected Tags</p>
                    <div className="flex flex-wrap gap-1">
                      {photo.tags.map((tag) => (
                        <span
                          key={tag}
                          className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] text-primary font-medium capitalize"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                  </MetaRow>
                )}

                {photo.path && (
                  <MetaRow icon={<Info size={15} className="text-muted-foreground mt-0.5" />}>
                    <p className="text-[10px] text-muted-foreground break-all">{photo.path}</p>
                    <p className="text-[10px] text-muted-foreground">Library path</p>
                  </MetaRow>
                )}

                {photo.width && photo.height && (
                  <div className="pt-2 border-t border-border/60 flex items-center justify-between text-muted-foreground text-[11px] mono">
                    <span>Dimensions</span>
                    <span>{photo.width} × {photo.height}</span>
                  </div>
                )}
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

/** Small helper to keep metadata rows DRY */
function MetaRow({ icon, children }) {
  return (
    <div className="flex items-start gap-3">
      {icon}
      <div>{children}</div>
    </div>
  );
}
