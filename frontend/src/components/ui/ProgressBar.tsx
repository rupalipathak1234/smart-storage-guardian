import { cn } from "@/utils/format";

interface ProgressBarProps {
  value: number;
  label?: string;
  tone?: "info" | "success" | "warning" | "danger";
  className?: string;
}

const FILL_CLASSES = {
  info: "bg-sky-500",
  success: "bg-emerald-500",
  warning: "bg-amber-500",
  danger: "bg-rose-500",
};

export function ProgressBar({
  value,
  label,
  tone = "info",
  className,
}: ProgressBarProps) {
  const clamped = Math.max(0, Math.min(100, value));
  return (
    <div
      role="progressbar"
      aria-valuenow={clamped}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label ?? "Progress"}
      className={cn("h-2 w-full overflow-hidden rounded-full bg-[#1e2430]", className)}
    >
      <div
        className={cn("h-full transition-all duration-300", FILL_CLASSES[tone])}
        style={{ width: `${clamped}%` }}
      />
    </div>
  );
}
