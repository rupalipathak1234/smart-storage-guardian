import type { HTMLAttributes } from "react";
import { cn } from "@/utils/format";

export type BadgeTone = "neutral" | "info" | "success" | "warning" | "danger";

interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
}

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: "border-slate-700/80 bg-slate-800/70 text-slate-300",
  info: "border-sky-500/35 bg-sky-950/50 text-sky-300",
  success: "border-emerald-500/35 bg-emerald-950/45 text-emerald-300",
  warning: "border-amber-500/35 bg-amber-950/45 text-amber-300",
  danger: "border-rose-500/35 bg-rose-950/45 text-rose-300",
};

export function Badge({ tone = "neutral", className, ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium whitespace-nowrap",
        TONE_CLASSES[tone],
        className,
      )}
      {...props}
    />
  );
}
