import React from "react";
import { AbsoluteFill, Audio, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { CATEGORY_THEME, CategoryKey, FONT_STACK, SubtitleCue, WatchlistEvent } from "../types";
import { SubtitleBar } from "./SubtitleBar";

export interface OutroGalleryItem {
  image: string;
  label: string;
  category: CategoryKey;
  objectPosition?: string;
}

interface OutroSceneProps {
  audio: string;
  watchlist: WatchlistEvent[];
  cta: string;
  cues: SubtitleCue[];
  gallery?: OutroGalleryItem[];
}

export const OutroScene: React.FC<OutroSceneProps> = ({
  audio,
  watchlist,
  cta,
  cues,
  gallery = [],
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  return (
    <AbsoluteFill
      style={{
        background: "radial-gradient(circle at 25% 20%, #312e81 0%, #0b101b 48%, #05070d 100%)",
        fontFamily: FONT_STACK,
        color: "#f8fafc",
        padding: "60px 56px 48px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
      }}
    >
      <Audio src={staticFile(audio)} />

      <div>
        <div
          style={{
            display: "inline-block",
            padding: "10px 22px",
            borderRadius: 999,
            backgroundColor: "rgba(251, 191, 36, 0.16)",
            border: "1px solid rgba(251, 191, 36, 0.48)",
            color: "#fcd34d",
            fontSize: 23,
            fontWeight: 800,
            letterSpacing: "0.06em",
          }}
        >
          NEXT WEEK WATCHLIST · 下周风向标
        </div>
        <h2 style={{ marginTop: 20, marginBottom: 26, fontSize: 54, fontWeight: 900, lineHeight: 1.15 }}>
          下周重点盯这几件事
        </h2>

        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {watchlist.map((ev, idx) => {
            const pop = spring({
              frame: Math.max(0, frame - 6 - idx * 6),
              fps,
              config: { damping: 16, stiffness: 150 },
            });
            const theme = CATEGORY_THEME[ev.category] || CATEGORY_THEME.us_stock;
            return (
              <div
                key={idx}
                style={{
                  opacity: pop,
                  transform: `translateX(${interpolate(pop, [0, 1], [-28, 0])}px)`,
                  backgroundColor: "rgba(15, 23, 42, 0.78)",
                  border: `1px solid ${theme.border}`,
                  borderLeft: `8px solid ${theme.accent}`,
                  borderRadius: 18,
                  padding: "22px 26px",
                  display: "flex",
                  alignItems: "center",
                  gap: 22,
                }}
              >
                <div
                  style={{
                    minWidth: 112,
                    fontSize: 25,
                    fontWeight: 800,
                    color: theme.accent,
                  }}
                >
                  {ev.day}
                </div>
                <div style={{ fontSize: 30, fontWeight: 700, color: "#f8fafc", lineHeight: 1.3 }}>
                  {ev.title}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Visual triptych strip filling middle space with this week's key sector photos */}
      {gallery.length > 0 ? (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: `repeat(${Math.min(gallery.length, 3)}, 1fr)`,
            gap: 18,
            marginTop: 24,
            marginBottom: 24,
          }}
        >
          {gallery.slice(0, 3).map((g, idx) => {
            const pop = spring({
              frame: Math.max(0, frame - 14 - idx * 6),
              fps,
              config: { damping: 16, stiffness: 135 },
            });
            const scale = interpolate(frame, [0, 360], [1.0, 1.07], { extrapolateRight: "clamp" });
            const theme = CATEGORY_THEME[g.category] || CATEGORY_THEME.us_stock;
            return (
              <div
                key={idx}
                style={{
                  position: "relative",
                  height: 310,
                  borderRadius: 22,
                  overflow: "hidden",
                  border: `1.5px solid ${theme.border}`,
                  opacity: pop,
                  transform: `translateY(${interpolate(pop, [0, 1], [24, 0])}px)`,
                  boxShadow: "0 18px 42px rgba(0, 0, 0, 0.45)",
                }}
              >
                <Img
                  src={staticFile(g.image)}
                  style={{
                    width: "100%",
                    height: "100%",
                    objectFit: "cover",
                    objectPosition: g.objectPosition || "center 25%",
                    transform: `scale(${scale})`,
                  }}
                />
                <div
                  style={{
                    position: "absolute",
                    inset: 0,
                    background:
                      "linear-gradient(180deg, rgba(5,8,15,0.08) 35%, rgba(5,8,15,0.88) 100%)",
                  }}
                />
                <div
                  style={{
                    position: "absolute",
                    left: 14,
                    right: 14,
                    bottom: 14,
                    display: "flex",
                    flexDirection: "column",
                    gap: 4,
                  }}
                >
                  <span
                    style={{
                      alignSelf: "flex-start",
                      fontSize: 17,
                      fontWeight: 800,
                      color: theme.accent,
                      backgroundColor: "rgba(7, 10, 18, 0.78)",
                      padding: "3px 10px",
                      borderRadius: 8,
                    }}
                  >
                    {theme.label}
                  </span>
                  <span
                    style={{
                      fontSize: 21,
                      fontWeight: 800,
                      color: "#f8fafc",
                      lineHeight: 1.25,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {g.label}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <SubtitleBar cues={cues} accentColor="#fbbf24" compact />
        <div
          style={{
            textAlign: "center",
            fontSize: 25,
            fontWeight: 700,
            color: "#94a3b8",
            letterSpacing: "0.04em",
          }}
        >
          {cta}
        </div>
      </div>
    </AbsoluteFill>
  );
};
