import { useEffect, useId, useState, type ReactNode } from "react";

export interface InfoTooltipProps {
  /** Visible content of the focusable trigger button. */
  trigger: ReactNode;
  /** Accessible name of the trigger when its visible content is not text (an icon). */
  triggerLabel?: string;
  /** Tooltip body. Screen readers get it as the trigger's accessible description. */
  children: ReactNode;
  /** Edge of the trigger the tooltip lines up with. Use "end" near the right edge of the screen. */
  align?: "start" | "end";
  className?: string;
  triggerClassName?: string;
}

/** Small "i" in a circle, drawn in the current text colour. Decorative: the trigger carries the name. */
export function InfoIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className={`shrink-0 ${className}`}>
      <circle cx="8" cy="8" r="6.75" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M8 7.2v4.3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="8" cy="4.8" r="0.95" fill="currentColor" />
    </svg>
  );
}

/**
 * Hover and keyboard tooltip (WCAG 1.4.13): opens on pointer hover or keyboard focus, stays open
 * while the pointer is over it, and closes on Escape.
 *
 * The body is always in the DOM and linked with `aria-describedby`, so assistive technology reads
 * it on focus. While closed it is visually hidden (`sr-only`), not removed.
 */
export function InfoTooltip({
  trigger,
  triggerLabel,
  children,
  align = "start",
  className = "",
  triggerClassName = "",
}: InfoTooltipProps) {
  const tooltipId = useId();
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const open = (hovered || focused) && !dismissed;

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDismissed(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  const position = align === "end" ? "right-0" : "left-0";

  return (
    <div
      className={`relative inline-flex ${className}`}
      onMouseEnter={() => {
        setHovered(true);
        setDismissed(false);
      }}
      onMouseLeave={() => setHovered(false)}
    >
      <button
        type="button"
        aria-label={triggerLabel}
        aria-describedby={tooltipId}
        className={`inline-flex cursor-help items-center gap-1 rounded-sm ${triggerClassName}`}
        onFocus={() => {
          setFocused(true);
          setDismissed(false);
        }}
        onBlur={() => setFocused(false)}
      >
        {trigger}
      </button>
      <div
        role="tooltip"
        id={tooltipId}
        data-open={open ? "true" : "false"}
        className={
          open
            ? `absolute top-full ${position} z-50 mt-1 w-max max-w-72 rounded-md border border-border bg-surface-2 p-2 text-left text-xs leading-relaxed font-normal text-text shadow-lg`
            : "sr-only"
        }
      >
        {children}
      </div>
    </div>
  );
}
