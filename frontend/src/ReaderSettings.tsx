import { useLayoutEffect, useRef, useState } from "react";
import { Check, Minus, Plus, RotateCcw } from "lucide-react";
import {
  readingPoint,
  restorePoint,
  type Reader,
  type ReadingPoint,
} from "./readingPosition";

const choices = {
  theme: { light: "浅色", paper: "暖纸", dark: "深色" },
  font: { serif: "宋体", sans: "系统字体" },
  leading: { compact: "紧凑", regular: "适中", loose: "宽松" },
  spacing: { compact: "紧凑", regular: "适中", loose: "宽松" },
  width: { slim: "窄", regular: "适中", wide: "宽" },
};
type Preferences = {
  [K in keyof typeof choices]: keyof (typeof choices)[K];
} & {
  size: number;
  immersive: boolean;
};
const defaults: Preferences = {
  size: 20,
  theme: "light",
  font: "serif",
  leading: "regular",
  spacing: "regular",
  width: "regular",
  immersive: false,
};
const storageKey = "reading-preferences";
function initialSettings(): Preferences {
  const prefs = { ...defaults };
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) || "{}");
    const size = Number(stored?.size ?? localStorage.getItem("text-size"));
    if (Number.isInteger(size) && size >= 14 && size <= 30) prefs.size = size;
    prefs.immersive = stored?.immersive === true;
    for (const name of Object.keys(choices) as (keyof typeof choices)[]) {
      if (Object.hasOwn(choices[name], stored?.[name]))
        Object.assign(prefs, { [name]: stored[name] });
    }
  } catch {
    /* Use the default layout if a saved preference is invalid. */
  }
  return prefs;
}

export function useReaderSettings(reader: Reader) {
  const [prefs, setPrefs] = useState(initialSettings);
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem("assistant-collapsed") === "true",
  );
  const anchor = useRef<ReadingPoint | undefined>(undefined);
  function rememberPosition() {
    anchor.current =
      window.scrollY > 0 ? readingPoint(reader.current) : undefined;
  }
  function toggleAssistant() {
    rememberPosition();
    localStorage.setItem("assistant-collapsed", String(!collapsed));
    setCollapsed(!collapsed);
  }
  function change(patch: Partial<Preferences>) {
    rememberPosition();
    setPrefs((prev) => ({ ...prev, ...patch }));
  }
  useLayoutEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = prefs.theme;
    root.dataset.immersive = String(prefs.immersive);
    root.style.setProperty(
      "--reading-font",
      prefs.font === "serif" ? "var(--serif)" : "system-ui, sans-serif",
    );
    root.style.setProperty("--reading-size", prefs.size + "px");
    root.style.setProperty(
      "--leading",
      String({ compact: 1.6, regular: 1.9, loose: 2.2 }[prefs.leading]),
    );
    root.style.setProperty(
      "--spacing",
      { compact: ".4em", regular: ".8em", loose: "1.2em" }[prefs.spacing],
    );
    root.style.setProperty(
      "--measure",
      { slim: "560px", regular: "700px", wide: "860px" }[prefs.width],
    );
    localStorage.setItem(storageKey, JSON.stringify(prefs));
  }, [prefs]);
  useLayoutEffect(() => {
    if (reader.current && anchor.current)
      restorePoint(reader.current, anchor.current);
    anchor.current = undefined;
  }, [prefs, collapsed, reader]);
  return { prefs, change, collapsed, toggleAssistant };
}

export function ReaderSettings({
  prefs,
  change,
}: ReturnType<typeof useReaderSettings>) {
  function options(name: keyof typeof choices, label: string) {
    return (
      <div className={"preference " + name} role="group" aria-label={label}>
        <span>{label}</span>
        <div>
          {Object.entries(choices[name]).map(([key, text]) => (
            <button
              key={key}
              aria-pressed={prefs[name] === key}
              onClick={() => change({ [name]: key })}
            >
              {name === "theme" && (
                <i data-swatch={key}>
                  {key === prefs.theme && <Check size={15} />}
                </i>
              )}
              {text}
            </button>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="settings">
      <div className="sampleText">海上升起一轮明月，白塔的灯亮了。</div>
      {options("theme", "主题")}
      {options("font", "字体")}
      <div className="preference" role="group" aria-label="字号">
        <span>字号</span>
        <div>
          <button
            aria-label="减小字号"
            disabled={prefs.size <= 14}
            onClick={() => change({ size: prefs.size - 1 })}
          >
            <Minus size={18} />
          </button>
          <output>{prefs.size} px</output>
          <button
            aria-label="增大字号"
            disabled={prefs.size >= 30}
            onClick={() => change({ size: prefs.size + 1 })}
          >
            <Plus size={18} />
          </button>
        </div>
      </div>
      {options("leading", "行距")}
      {options("spacing", "段距")}
      {options("width", "行宽")}
      <div className="settingsFooter">
        <button
          onClick={() => change({ ...defaults, immersive: prefs.immersive })}
        >
          <RotateCcw size={15} />
          恢复默认排版
        </button>
        <details>
          <summary>快捷键</summary>
          <p>← / → 切章　C 目录　A 助手　I 沉浸　Esc 退出</p>
        </details>
      </div>
    </div>
  );
}
