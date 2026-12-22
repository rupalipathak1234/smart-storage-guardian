import {
  BarChart3,
  CopyCheck,
  FileArchive,
  FolderSearch,
  History,
  LayoutDashboard,
  Lightbulb,
  Settings,
} from "lucide-react";
import type { ComponentType } from "react";
import type { PageId } from "@/types/storage";

export interface NavItem {
  id: PageId;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

export const NAV_ITEMS: NavItem[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "scan", label: "Scan", icon: FolderSearch },
  { id: "analytics", label: "Storage Analytics", icon: BarChart3 },
  { id: "large-files", label: "Large Files", icon: FileArchive },
  { id: "duplicates", label: "Duplicates", icon: CopyCheck },
  { id: "recommendations", label: "Recommendations", icon: Lightbulb },
  { id: "history", label: "Scan History", icon: History },
  { id: "settings", label: "Settings", icon: Settings },
];
