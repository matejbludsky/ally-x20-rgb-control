import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { callable, definePlugin } from "@decky/api";
import {
  DropdownItem,
  gamepadSliderClasses,
  PanelSection,
  PanelSectionRow,
  SliderField,
  staticClasses,
} from "@decky/ui";

type Mode = "off" | "solid" | "pulse" | "rainbow" | "flash" | "circle";

type Settings = {
  enabled: boolean;
  mode: Mode;
  brightness: number;
  speed: number;
  color: string;
  zones: string[];
};

type Status = {
  available: boolean;
  lamp_count: number | null;
  endpoint: string;
  status: string;
  error: string;
  mode: string;
};

const MODE_OPTIONS = [
  { data: "off" as const, label: "No LED" },
  { data: "solid" as const, label: "Solid" },
  { data: "pulse" as const, label: "Breathing" },
  { data: "rainbow" as const, label: "Rainbow" },
  { data: "flash" as const, label: "Flash" },
  { data: "circle" as const, label: "Circle" },
];

const DEFAULT_SETTINGS: Settings = {
  enabled: true,
  mode: "solid",
  brightness: 100,
  speed: 50,
  color: "#FF00FF",
  zones: ["#FF00FF", "#FF00FF", "#FF00FF", "#FF00FF"],
};

const getSettings = callable<[], Settings>("get_settings");
const getStatus = callable<[], Status>("get_status");
const applySettings = callable<[Settings], Settings & { status: string }>(
  "apply_settings",
);

function hueToHex(hue: number): string {
  const normalized = ((hue % 360) + 360) % 360;
  const sector = normalized / 60;
  const chroma = 1;
  const second = chroma * (1 - Math.abs((sector % 2) - 1));
  let red = 0;
  let green = 0;
  let blue = 0;
  if (sector < 1) [red, green] = [chroma, second];
  else if (sector < 2) [red, green] = [second, chroma];
  else if (sector < 3) [green, blue] = [chroma, second];
  else if (sector < 4) [green, blue] = [second, chroma];
  else if (sector < 5) [red, blue] = [second, chroma];
  else [red, blue] = [chroma, second];
  return `#${[red, green, blue]
    .map((channel) => Math.round(channel * 255).toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase()}`;
}

function hexToHue(value: string): number {
  const [red, green, blue] = [1, 3, 5].map(
    (offset) => parseInt(value.slice(offset, offset + 2), 16) / 255,
  );
  const maximum = Math.max(red, green, blue);
  const minimum = Math.min(red, green, blue);
  const delta = maximum - minimum;
  if (delta === 0) return 0;
  if (maximum === red) return (60 * ((green - blue) / delta) + 360) % 360;
  if (maximum === green) return 60 * ((blue - red) / delta + 2);
  return 60 * ((red - green) / delta + 4);
}

function Content() {
  const [settings, setSettings] = useState(DEFAULT_SETTINGS);
  const [hue, setHue] = useState(hexToHue(DEFAULT_SETTINGS.color));
  const [status, setStatus] = useState<Status>({
    available: false,
    lamp_count: null,
    endpoint: "",
    status: "Loading...",
    error: "",
    mode: "solid",
  });
  const [busy, setBusy] = useState(false);
  const colorTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const pendingSettings = useRef<Settings>(DEFAULT_SETTINGS);

  const selectedMode =
    MODE_OPTIONS.find((option) => option.data === settings.mode) ?? MODE_OPTIONS[1];

  const apply = useCallback(
    async (nextSettings: Settings) => {
      setBusy(true);
      try {
        const result = await applySettings(nextSettings);
        const applied = {
          enabled: result.enabled,
          mode: result.mode,
          brightness: result.brightness,
          speed: result.speed,
          color: result.color,
          zones: result.zones,
        };
        pendingSettings.current = applied;
        setSettings(applied);
        setHue(hexToHue(result.color));
        setStatus((current) => ({
          ...current,
          status: result.status,
          mode: result.mode,
          error: "",
        }));
      } catch (error) {
        setStatus((current) => ({
          ...current,
          status: "Update failed",
          error: error instanceof Error ? error.message : String(error),
        }));
      } finally {
        setBusy(false);
      }
    },
    [],
  );

  useEffect(() => {
    let active = true;
    Promise.all([getSettings(), getStatus()])
      .then(([saved, hardware]) => {
        if (!active) return;
        pendingSettings.current = saved;
        setSettings(saved);
        setHue(hexToHue(saved.color));
        setStatus(hardware);
      })
      .catch((error: unknown) => {
        if (!active) return;
        setStatus((current) => ({
          ...current,
          error: error instanceof Error ? error.message : String(error),
        }));
      });
    return () => {
      active = false;
      clearTimeout(colorTimer.current);
    };
  }, []);

  const updateLocal = (patch: Partial<Settings>) => {
    const nextSettings = { ...pendingSettings.current, ...patch };
    pendingSettings.current = nextSettings;
    setSettings(nextSettings);
    return nextSettings;
  };

  const update = (patch: Partial<Settings>) => {
    clearTimeout(colorTimer.current);
    const nextSettings = updateLocal(patch);
    void apply(nextSettings);
  };

  const updateHue = (value: number) => {
    const rounded = Math.round(value);
    setHue(rounded);
    const nextSettings = updateLocal({ color: hueToHex(rounded) });
    clearTimeout(colorTimer.current);
    colorTimer.current = setTimeout(() => void apply(nextSettings), 180);
  };

  const updateBrightness = (value: number) => {
    const nextSettings = updateLocal({ brightness: Math.round(value) });
    clearTimeout(colorTimer.current);
    colorTimer.current = setTimeout(() => void apply(nextSettings), 180);
  };

  const stateLine = useMemo(() => {
    if (status.error) return status.error;
    if (status.lamp_count)
      return `${status.status} · ${status.lamp_count} LEDs ready`;
    return status.status;
  }, [status]);

  return (
    <>
      <PanelSection title="Lighting">
      <PanelSectionRow>
        <DropdownItem
          label="Effect"
          rgOptions={MODE_OPTIONS}
          selectedOption={selectedMode}
          disabled={busy}
          onChange={(option) => update({ mode: option.data as Mode })}
        />
      </PanelSectionRow>

      {!["off", "rainbow"].includes(settings.mode) && (
        <PanelSectionRow>
          <SliderField
            label={
              <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                Color
                <span
                  aria-hidden="true"
                  style={{
                    width: 14,
                    height: 14,
                    borderRadius: 3,
                    background: settings.color,
                    border: "1px solid rgba(255,255,255,.35)",
                  }}
                />
              </span>
            }
            description={settings.color}
            value={hue}
            min={0}
            max={359}
            step={1}
            validValues="range"
            showValue
            valueSuffix="°"
            disabled={busy || settings.brightness === 0}
            className="AllyX20HueSlider"
            onChange={updateHue}
          />
        </PanelSectionRow>
      )}

      <PanelSectionRow>
        <SliderField
          label="Brightness"
          value={settings.brightness}
          min={0}
          max={100}
          step={1}
          validValues="range"
          showValue
          valueSuffix="%"
          disabled={busy || settings.mode === "off"}
          className="AllyX20BrightnessSlider"
          onChange={updateBrightness}
        />
      </PanelSectionRow>

      {!["off", "solid"].includes(settings.mode) && (
        <PanelSectionRow>
          <SliderField
            label="Speed"
            value={settings.speed}
            min={0}
            max={100}
            step={1}
            validValues="range"
            showValue
            valueSuffix="%"
            disabled={busy || settings.brightness === 0}
            className="AllyX20SpeedSlider"
            onChange={(value) => {
              const nextSettings = updateLocal({ speed: Math.round(value) });
              clearTimeout(colorTimer.current);
              colorTimer.current = setTimeout(() => void apply(nextSettings), 180);
            }}
          />
        </PanelSectionRow>
      )}

      <style>
        {`
          .AllyX20HueSlider .${gamepadSliderClasses.SliderTrackDark} {
            background: linear-gradient(
              to right,
              #ff0000,
              #ffff00,
              #00ff00,
              #00ffff,
              #0000ff,
              #ff00ff,
              #ff0000
            ) !important;
            --left-track-color: transparent !important;
            --colored-toggles-main-color: transparent !important;
          }
          .AllyX20BrightnessSlider .${gamepadSliderClasses.SliderTrackDark} {
            background: linear-gradient(to right, #050505, hsl(${hue}, 100%, 50%)) !important;
            --left-track-color: transparent !important;
            --colored-toggles-main-color: transparent !important;
          }
          .AllyX20SpeedSlider .${gamepadSliderClasses.SliderTrackDark} {
            background: linear-gradient(to right, #1f2937, #60a5fa) !important;
            --left-track-color: transparent !important;
            --colored-toggles-main-color: transparent !important;
          }
        `}
      </style>

      <PanelSectionRow>
        <div
          style={{
            color: status.error ? "#ff7878" : "inherit",
            whiteSpace: "normal",
            fontSize: 12,
          }}
        >
          <span
            aria-hidden="true"
            style={{
              display: "inline-block",
              width: 8,
              height: 8,
              marginRight: 7,
              borderRadius: "50%",
              background: status.error
                ? "#ff7878"
                : status.available
                  ? "#4ade80"
                  : "#fbbf24",
            }}
          />
          {busy ? "Applying..." : stateLine}
        </div>
      </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin(() => ({
  name: "Ally X20 RGB Control",
  titleView: (
    <div className={staticClasses.Title}>Ally X20 RGB Control</div>
  ),
  content: <Content />,
  icon: (
    <svg viewBox="0 0 24 24" width="1em" height="1em" aria-hidden="true">
      <path
        fill="currentColor"
        d="M7 4a3 3 0 1 0 0 6 3 3 0 0 0 0-6Zm10 10a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM7 2a5 5 0 1 0 0 10 5 5 0 0 0 0-10Zm10 10a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z"
      />
      <circle cx="7" cy="7" r="1.5" fill="currentColor" />
      <circle cx="17" cy="17" r="1.5" fill="currentColor" />
    </svg>
  ),
}));
