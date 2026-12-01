export type CategoryKey = "us_stock" | "ai" | "crypto" | "macro";
export type LayoutMode = "cinematic" | "split";

export interface SubtitleCue {
  startFrame: number;
  endFrame: number;
  text: string;
}

export interface MarketItem {
  symbol: string;
  name: string;
  category: CategoryKey;
  price: string;
  change_pct: string;
  is_up: boolean;
  sparkline: number[];
}

export interface ResolvedShot {
  image: string | null;
  width: number;
  height: number;
  layout: LayoutMode;
  object_position?: string;
  caption_badge?: string;
  source_note?: string;
}

export interface WeeklyNewsItem {
  id: string;
  category: CategoryKey;
  tag: string;
  title: string;
  subtitle: string;
  metric_value?: string;
  metric_label?: string;
  metric_is_up?: boolean;
  highlights?: string[];
  source?: string;
  audio: string;
  durationInFrames: number;
  cues: SubtitleCue[];
  shots: ResolvedShot[];
}

export interface WatchlistEvent {
  day: string;
  title: string;
  category: CategoryKey;
}

export interface WeeklyBriefingProps {
  fps: number;
  width: number;
  height: number;
  totalDurationInFrames: number;
  weekLabel: string;
  dateRange: string;
  title: string;
  subtitle: string;
  bgmAudio?: string;
  intro: {
    audio: string;
    durationInFrames: number;
    marketSnapshot: MarketItem[];
    cues: SubtitleCue[];
  };
  items: WeeklyNewsItem[];
  outro: {
    audio: string;
    durationInFrames: number;
    watchlist: WatchlistEvent[];
    cta: string;
    cues: SubtitleCue[];
  };
}

export const CATEGORY_THEME: Record<
  CategoryKey,
  { label: string; accent: string; softBg: string; border: string }
> = {
  us_stock: {
    label: "美股 · 宏观",
    accent: "#38bdf8",
    softBg: "rgba(56, 189, 248, 0.16)",
    border: "rgba(56, 189, 248, 0.45)",
  },
  ai: {
    label: "AI · 算力前沿",
    accent: "#a855f7",
    softBg: "rgba(168, 85, 247, 0.18)",
    border: "rgba(168, 85, 247, 0.48)",
  },
  crypto: {
    label: "加密 · 链上资金",
    accent: "#f59e0b",
    softBg: "rgba(245, 158, 11, 0.18)",
    border: "rgba(245, 158, 11, 0.48)",
  },
  macro: {
    label: "大宗 · 宏观",
    accent: "#34d399",
    softBg: "rgba(52, 211, 153, 0.16)",
    border: "rgba(52, 211, 153, 0.45)",
  },
};

export const FONT_STACK =
  '"Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", "Inter", system-ui, sans-serif';
