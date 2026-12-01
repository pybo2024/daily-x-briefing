import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { CATEGORY_THEME, FONT_STACK, ResolvedShot, WeeklyNewsItem } from "../types";
import { SubtitleBar } from "./SubtitleBar";

interface NewsSceneProps {
  item: WeeklyNewsItem;
  index: number;
  totalItems: number;
  weekLabel: string;
}

const DarkFallbackBackdrop: React.FC<{ accent: string }> = ({ accent }) => (
  <AbsoluteFill
    style={{
      background: `radial-gradient(circle at 72% 28%, ${accent}44 0%, #0d1322 48%, #05070d 100%)`,
    }}
  />
);

export const NewsScene: React.FC<NewsSceneProps> = ({ item, index, totalItems, weekLabel }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const theme = CATEGORY_THEME[item.category] || CATEGORY_THEME.us_stock;

  const shots: ResolvedShot[] =
    item.shots && item.shots.length > 0
      ? item.shots
      : [{ image: null, width: 0, height: 0, layout: "cinematic" }];

  // Evenly divide scene frames across shots
  const shotLen = Math.max(1, Math.floor(item.durationInFrames / shots.length));
  const activeShotIdx = Math.min(shots.length - 1, Math.floor(frame / shotLen));
  const activeShot = shots[activeShotIdx];
  const shotLocalFrame = frame - activeShotIdx * shotLen;

  // Smooth crossfade on shot start
  const shotOpacity = interpolate(shotLocalFrame, [0, 12], [0, 1], { extrapolateRight: "clamp" });

  // Ken Burns slow motion
  const kbScale = interpolate(shotLocalFrame, [0, shotLen], [1.0, 1.11], {
    extrapolateRight: "clamp",
  });
  const kbTranslateX = interpolate(
    shotLocalFrame,
    [0, shotLen],
    [activeShotIdx % 2 === 0 ? 0 : -18, activeShotIdx % 2 === 0 ? -18 : 0],
    { extrapolateRight: "clamp" }
  );

  // Card entrance spring
  const cardSpring = spring({
    frame: Math.max(0, frame - 6),
    fps,
    config: { damping: 16, stiffness: 140 },
  });
  const cardY = interpolate(cardSpring, [0, 1], [32, 0]);

  const metricColor = item.metric_is_up === false ? "#f87171" : "#34d399";
  const isSplit = activeShot.layout === "split";

  // Top progress segments bar
  const TopChrome = (
    <div style={{ width: "100%", zIndex: 10 }}>
      <div style={{ display: "flex", gap: 10, marginBottom: 22 }}>
        {Array.from({ length: totalItems }).map((_, i) => {
          const filled =
            i < index ? 1 : i === index ? Math.min(1, frame / Math.max(1, item.durationInFrames)) : 0;
          return (
            <div
              key={i}
              style={{
                flex: 1,
                height: 6,
                borderRadius: 999,
                backgroundColor: "rgba(255,255,255,0.22)",
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  width: `${(filled * 100).toFixed(1)}%`,
                  height: "100%",
                  backgroundColor: i === index ? theme.accent : "#f8fafc",
                }}
              />
            </div>
          );
        })}
      </div>

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12, minWidth: 0, overflow: "hidden" }}>
          <span
            style={{
              padding: "8px 18px",
              borderRadius: 999,
              backgroundColor: theme.softBg,
              border: `1.5px solid ${theme.border}`,
              color: theme.accent,
              fontSize: 22,
              fontWeight: 800,
              letterSpacing: "0.03em",
              whiteSpace: "nowrap",
              flexShrink: 0,
            }}
          >
            {theme.label}
          </span>
          {item.tag ? (
            <span
              style={{
                fontSize: 22,
                color: "#cbd5e1",
                fontWeight: 600,
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {item.tag}
            </span>
          ) : null}
        </div>
        <span
          style={{
            fontSize: 22,
            color: "rgba(248,250,252,0.8)",
            fontWeight: 700,
            whiteSpace: "nowrap",
            flexShrink: 0,
          }}
        >
          {String(index + 1).padStart(2, "0")} / {String(totalItems).padStart(2, "0")}
        </span>
      </div>
    </div>
  );

  // =========================================================================
  // STYLE 4 (Auto-fallback for small images / charts / Drive screenshots)
  // =========================================================================
  if (isSplit) {
    const splitScale = interpolate(shotLocalFrame, [0, shotLen], [1.0, 1.04], {
      extrapolateRight: "clamp",
    });

    return (
      <AbsoluteFill
        style={{
          backgroundColor: "#0b0e14",
          fontFamily: FONT_STACK,
          color: "#f8fafc",
          padding: "50px 52px 46px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        <Audio src={staticFile(item.audio)} />
        {TopChrome}

        {/* Top 54% rounded media viewport: blurred ambient fill + crisp contained image */}
        <div
          style={{
            position: "relative",
            width: "100%",
            height: 620,
            borderRadius: 28,
            overflow: "hidden",
            border: "1.5px solid rgba(255,255,255,0.12)",
            backgroundColor: "#0f172a",
            marginTop: 22,
            opacity: shotOpacity,
            boxShadow: "0 24px 60px rgba(0,0,0,0.55)",
          }}
        >
          {activeShot.image ? (
            <>
              {/* Blurred ambient background fill */}
              <Img
                src={staticFile(activeShot.image)}
                style={{
                  position: "absolute",
                  inset: -24,
                  width: "calc(100% + 48px)",
                  height: "calc(100% + 48px)",
                  objectFit: "cover",
                  filter: "blur(26px) brightness(0.45)",
                  transform: "scale(1.1)",
                }}
              />
              {/* Crisp foreground image without cropping or stretching */}
              <div
                style={{
                  position: "absolute",
                  inset: 18,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  transform: `scale(${splitScale})`,
                }}
              >
                <Img
                  src={staticFile(activeShot.image)}
                  style={{
                    maxWidth: "100%",
                    maxHeight: "100%",
                    objectFit: "contain",
                    borderRadius: 16,
                    boxShadow: "0 12px 36px rgba(0,0,0,0.45)",
                  }}
                />
              </div>
            </>
          ) : (
            <DarkFallbackBackdrop accent={theme.accent} />
          )}

          {/* Optional shot badge */}
          {activeShot.caption_badge ? (
            <div
              style={{
                position: "absolute",
                top: 20,
                left: 20,
                padding: "8px 18px",
                borderRadius: 12,
                backgroundColor: "rgba(7,10,18,0.75)",
                border: "1px solid rgba(255,255,255,0.16)",
                fontSize: 22,
                fontWeight: 700,
                color: "#e2e8f0",
              }}
            >
              {activeShot.caption_badge}
            </div>
          ) : null}

          {/* Metric pill in bottom-right of media frame */}
          {item.metric_value ? (
            <div
              style={{
                position: "absolute",
                bottom: 20,
                right: 20,
                padding: "12px 22px",
                borderRadius: 16,
                backgroundColor: "rgba(7, 10, 18, 0.86)",
                border: `1.5px solid ${metricColor}`,
                display: "flex",
                alignItems: "baseline",
                gap: 12,
              }}
            >
              <span style={{ fontSize: 38, fontWeight: 900, color: metricColor }}>
                {item.metric_value}
              </span>
              {item.metric_label ? (
                <span style={{ fontSize: 22, color: "#cbd5e1", fontWeight: 600 }}>
                  {item.metric_label}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>

        {/* Bottom clean editorial typography + dynamic subtitle */}
        <div
          style={{
            flex: 1,
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            paddingTop: 26,
          }}
        >
          <div style={{ opacity: cardSpring, transform: `translateY(${cardY}px)` }}>
            <h2
              style={{
                margin: 0,
                fontSize: 48,
                fontWeight: 900,
                lineHeight: 1.2,
                color: "#f8fafc",
                letterSpacing: "-0.01em",
              }}
            >
              {item.title}
            </h2>
            {item.subtitle ? (
              <p
                style={{
                  margin: "12px 0 0",
                  fontSize: 26,
                  color: "#94a3b8",
                  lineHeight: 1.38,
                  fontWeight: 500,
                }}
              >
                {item.subtitle}
              </p>
            ) : null}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <SubtitleBar
              cues={item.cues}
              highlights={item.highlights}
              accentColor={theme.accent}
              compact
            />
            {item.source ? (
              <div style={{ textAlign: "right", fontSize: 20, color: "#64748b", fontWeight: 600 }}>
                {item.source}
              </div>
            ) : null}
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  // =========================================================================
  // STYLE 1 (Default: Wall Street Dark Full-Bleed Cinematic + Ken Burns)
  // =========================================================================
  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#060911",
        fontFamily: FONT_STACK,
        color: "#f8fafc",
        overflow: "hidden",
      }}
    >
      <Audio src={staticFile(item.audio)} />

      {/* Full-bleed image with Ken Burns slow motion */}
      <AbsoluteFill style={{ opacity: shotOpacity }}>
        {activeShot.image ? (
          <Img
            src={staticFile(activeShot.image)}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: activeShot.object_position || "center 25%",
              transform: `scale(${kbScale}) translateX(${kbTranslateX}px)`,
            }}
          />
        ) : (
          <DarkFallbackBackdrop accent={theme.accent} />
        )}
      </AbsoluteFill>

      {/* Cinematic dark gradient vignette for effortless readability */}
      <AbsoluteFill
        style={{
          background:
            "linear-gradient(180deg, rgba(5,8,15,0.78) 0%, rgba(5,8,15,0.18) 32%, rgba(5,8,15,0.52) 58%, rgba(5,8,15,0.95) 86%, rgba(5,8,15,0.99) 100%)",
        }}
      />

      {/* Foreground HUD overlay */}
      <AbsoluteFill
        style={{
          padding: "52px 54px 48px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        {TopChrome}

        {/* Middle-lower glass headline & metric card */}
        <div
          style={{
            marginTop: "auto",
            marginBottom: 26,
            opacity: cardSpring,
            transform: `translateY(${cardY}px)`,
            backgroundColor: "rgba(10, 15, 28, 0.66)",
            border: `1.5px solid ${theme.border}`,
            backdropFilter: "blur(18px)",
            borderRadius: 26,
            padding: "30px 34px",
            boxShadow: "0 20px 50px rgba(0, 0, 0, 0.5)",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 24 }}>
            <div style={{ flex: 1 }}>
              {activeShot.caption_badge ? (
                <div
                  style={{
                    fontSize: 22,
                    fontWeight: 700,
                    color: theme.accent,
                    marginBottom: 8,
                    letterSpacing: "0.03em",
                  }}
                >
                  {activeShot.caption_badge}
                </div>
              ) : null}
              <h2
                style={{
                  margin: 0,
                  fontSize: 48,
                  fontWeight: 900,
                  lineHeight: 1.2,
                  color: "#ffffff",
                }}
              >
                {item.title}
              </h2>
            </div>

            {item.metric_value ? (
              <div
                style={{
                  textAlign: "right",
                  flexShrink: 0,
                  paddingLeft: 20,
                  borderLeft: "1px solid rgba(255,255,255,0.16)",
                }}
              >
                <div
                  style={{
                    fontSize: 52,
                    fontWeight: 900,
                    color: metricColor,
                    lineHeight: 1.05,
                    fontVariantNumeric: "tabular-nums",
                  }}
                >
                  {item.metric_value}
                </div>
                {item.metric_label ? (
                  <div style={{ fontSize: 21, color: "#cbd5e1", marginTop: 6, fontWeight: 600 }}>
                    {item.metric_label}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>

          {item.subtitle ? (
            <p
              style={{
                margin: "16px 0 0",
                fontSize: 26,
                color: "#cbd5e1",
                lineHeight: 1.4,
                fontWeight: 500,
              }}
            >
              {item.subtitle}
            </p>
          ) : null}
        </div>

        {/* Bottom dynamic caption + source */}
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <SubtitleBar
            cues={item.cues}
            highlights={item.highlights}
            accentColor={theme.accent}
          />
          {item.source ? (
            <div
              style={{
                textAlign: "right",
                fontSize: 20,
                color: "rgba(203, 213, 225, 0.7)",
                fontWeight: 600,
              }}
            >
              {item.source}
            </div>
          ) : null}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
