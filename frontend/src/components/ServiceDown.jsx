/**
 * Shown while a Cove service does not answer, so that a stopped service never looks like an empty library.
 * The app keeps asking (see pages/Index.jsx) and reloads by itself once the service is back.
 */
import { AlertTriangle } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';

const describe = ({ photos, videos }) => (photos && videos ? 'photos and videos' : photos ? 'photos' : 'videos');

/** Slim notice above every page. */
export function ServiceDownBanner() {
  const unreachable = useAppStore((s) => s.unreachable);
  if (!unreachable.photos && !unreachable.videos) return null;
  return (
    <div role="alert" className="relative z-20 mx-7 my-2.5 flex flex-shrink-0 items-center gap-2.5 rounded-2xl border border-destructive/40 bg-destructive/10 px-4 py-2 text-[13px] text-foreground">
      <AlertTriangle size={15} className="flex-shrink-0 text-destructive" />
      <span>
        Cove can&rsquo;t reach your {describe(unreachable)} right now. Nothing is lost. Trying again&hellip; If this stays, start Cove again.
      </span>
    </div>
  );
}

/** Takes the place of a page's "nothing here yet" message. */
export function ServiceDown() {
  const unreachable = useAppStore((s) => s.unreachable);
  return (
    <div className="flex h-full flex-1 flex-col items-center justify-center gap-5 px-6 text-center">
      <div className="flex h-20 w-20 items-center justify-center rounded-full border border-border bg-card">
        <AlertTriangle size={32} strokeWidth={1.3} className="text-primary" />
      </div>
      <div className="max-w-[420px] space-y-2">
        <h2 className="font-display text-[28px] font-semibold text-foreground">Cove isn&rsquo;t answering</h2>
        <p className="text-[15px] leading-relaxed text-muted-foreground">
          Your {describe(unreachable)} are safe on this device, but the part of Cove that shows them has stopped. This page comes back by itself once it is running.
        </p>
      </div>
    </div>
  );
}
