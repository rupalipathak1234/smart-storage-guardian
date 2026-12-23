import { useEffect, type ReactNode } from "react";
import { X } from "lucide-react";
import { cn } from "@/utils/format";

interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: ReactNode;
  footer?: ReactNode;
  maxWidthClass?: string;
}

export function Dialog({
  open,
  onClose,
  title,
  subtitle,
  children,
  footer,
  maxWidthClass = "max-w-xl",
}: DialogProps) {
  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="dialog-title"
      onClick={onClose}
    >
      <div
        className={cn(
          "flex max-h-full w-full flex-col overflow-y-auto rounded-lg wrap-anywhere border border-[#2c3442] bg-[#141821] shadow-2xl",
          maxWidthClass,
        )}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-[#222833] px-5 py-4">
          <div>
            <h3 id="dialog-title" className="text-sm font-semibold text-slate-100">
              {title}
            </h3>
            {subtitle ? <p className="mt-0.5 text-xs text-slate-400">{subtitle}</p> : null}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="rounded p-1 text-slate-400 hover:bg-[#1f2530] hover:text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="min-h-0 max-h-[70vh] overflow-y-auto px-5 py-4 text-sm text-slate-200">
          {children}
        </div>

        {footer ? (
          <div className="flex items-center justify-end gap-2 border-t border-[#222833] bg-[#10141b] px-5 py-3">
            {footer}
          </div>
        ) : null}
      </div>
    </div>
  );
}
