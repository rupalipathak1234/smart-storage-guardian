import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/utils/format";

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger-outline";
type ButtonSize = "sm" | "md";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    "bg-sky-600 text-white hover:bg-sky-500 border border-sky-500/60 disabled:bg-slate-800 disabled:text-slate-500 disabled:border-slate-700",
  secondary:
    "bg-[#1b212c] text-slate-100 hover:bg-[#242c3a] border border-[#2f3848] disabled:opacity-50",
  ghost:
    "bg-transparent text-slate-300 hover:bg-[#1a202a] hover:text-white border border-transparent disabled:opacity-50",
  "danger-outline":
    "bg-rose-950/30 text-rose-200 hover:bg-rose-900/40 border border-rose-500/40 disabled:opacity-50",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: "h-8 px-3 text-xs",
  md: "h-9 px-4 text-sm",
};

export function Button({
  variant = "secondary",
  size = "md",
  className,
  type = "button",
  ...props
}: ButtonProps) {
  return (
    <button
      type={type}
      className={cn(
        "inline-flex items-center justify-center gap-2 rounded-md font-medium transition-colors cursor-pointer disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70 focus-visible:ring-offset-1 focus-visible:ring-offset-[#0c0f14]",
        VARIANT_CLASSES[variant],
        SIZE_CLASSES[size],
        className,
      )}
      {...props}
    />
  );
}
