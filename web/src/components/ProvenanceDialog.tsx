/**
 * Modal dialog around the data provenance panel, opened from the top bar (Requirements 3.3,
 * 10.2–10.2c).
 *
 * - A native `<dialog>` opened with `showModal()`: the rest of the page is inert (focus stays in
 *   the dialog), Escape closes it, and so do the Close button and a click on the backdrop. Focus
 *   goes back to the element that opened it. Where `showModal` is missing (jsdom), the `open`
 *   attribute is set instead.
 * - `GET /provenance?stage` is requested each time the dialog opens, so a backend that was still
 *   waking up when the page loaded does not leave a stale error behind.
 */
import { useEffect, useId, useRef, type MouseEvent } from "react";

import { PROVENANCE_TITLE, ProvenancePanel } from "./ProvenancePanel";
import { useProvenance } from "./provenance/useProvenance";

export interface ProvenanceDialogProps {
  readonly open: boolean;
  readonly onClose: () => void;
  readonly stage: number;
}

function ProvenanceContent({ stage, titleId }: { stage: number; titleId: string }) {
  const { provenance, loading, error, retry } = useProvenance(stage);
  return (
    <ProvenancePanel
      provenance={provenance}
      stage={stage}
      loading={loading}
      error={error}
      onRetry={retry}
      titleId={titleId}
    />
  );
}

export function ProvenanceDialog({ open, onClose, stage }: ProvenanceDialogProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const openerRef = useRef<Element | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog === null) return;
    if (open && !dialog.open) {
      openerRef.current = document.activeElement;
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    } else if (!open && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
    if (!open) {
      const opener = openerRef.current;
      openerRef.current = null;
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    }
  }, [open]);

  const onBackdropClick = (event: MouseEvent<HTMLDialogElement>) => {
    // The content wrapper fills the dialog, so only a click on the backdrop targets the dialog.
    if (event.target === event.currentTarget) onClose();
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={onClose}
      onClick={onBackdropClick}
      className="m-auto max-h-[min(90vh,60rem)] w-[min(44rem,calc(100vw-2rem))] overflow-y-auto rounded-lg border border-border bg-surface p-0 text-text shadow-2xl backdrop:bg-bg/80"
    >
      <div className="flex flex-col gap-3 p-4">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-text-muted">Sources, clock and assumptions behind every value</span>
          <button
            type="button"
            onClick={onClose}
            aria-label={`Close ${PROVENANCE_TITLE.toLowerCase()}`}
            className="rounded-md border border-border bg-surface-2 px-2.5 py-1 text-xs font-medium text-text hover:border-ecto/60"
          >
            Close
          </button>
        </div>
        {open ? <ProvenanceContent stage={stage} titleId={titleId} /> : null}
      </div>
    </dialog>
  );
}
