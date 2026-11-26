/* Generated from src/brand/tokens.json by src/brand/build-tokens.py - do not edit. */
const tokens = {
 "_about": "Quorate design tokens - the one source for every surface (Control Center, Cockpit login, Homepage, KDE Plasma, SDDM, Plymouth, GRUB, installer). Baseline set by the blueprint; U1 may add tokens but must not rename or recolor these without noting it in docs/decisions/ui-design-system.md.",
 "font": {
  "ui": "Inter, \"Noto Sans\", \"Segoe UI\", system-ui, sans-serif",
  "mono": "\"JetBrains Mono\", \"Noto Sans Mono\", ui-monospace, monospace",
  "display_weight": 650,
  "body_weight": 450,
  "size": {
   "xs": "12px",
   "sm": "13px",
   "base": "14px",
   "md": "15px",
   "lg": "17px",
   "xl": "20px",
   "2xl": "24px",
   "3xl": "30px",
   "4xl": "40px"
  },
  "line": {
   "tight": "1.2",
   "base": "1.5"
  }
 },
 "radius": {
  "sm": "6px",
  "md": "10px",
  "lg": "16px",
  "xl": "22px",
  "pill": "999px"
 },
 "space": {
  "1": "4px",
  "2": "8px",
  "3": "12px",
  "4": "16px",
  "5": "24px",
  "6": "32px",
  "7": "48px",
  "8": "64px"
 },
 "motion": {
  "fast": "120ms",
  "base": "200ms",
  "slow": "320ms",
  "ease": "cubic-bezier(.2,.8,.2,1)"
 },
 "layout": {
  "sidebar": "248px",
  "sidebar_collapsed": "64px",
  "topbar": "56px",
  "content_max": "1180px",
  "banner": "24px",
  "mobile": "640px"
 },
 "themes": {
  "consumer-dark": {
   "_name": "Quorate Night",
   "bg": "#0B0E14",
   "surface": "#141924",
   "surface_2": "#1C2333",
   "border": "#2A3346",
   "text": "#E6EAF2",
   "muted": "#8A94A8",
   "accent": "#7C5CFF",
   "accent_2": "#22D3EE",
   "accent_gradient": "linear-gradient(135deg,#7C5CFF 0%,#22D3EE 100%)",
   "on_accent": "#FFFFFF",
   "success": "#34D399",
   "warning": "#FBBF24",
   "danger": "#F87171",
   "info": "#60A5FA",
   "glass": "rgba(20,25,36,.72)",
   "shadow": "0 10px 30px rgba(0,0,0,.35)",
   "scheme": "dark",
   "accent_text": "#A28FFF",
   "accent_strong": "#6A4AF2",
   "success_text": "#34D399",
   "warning_text": "#FBBF24",
   "danger_text": "#F87171",
   "info_text": "#60A5FA",
   "border_strong": "#666F82",
   "focus": "#A28FFF",
   "overlay": "rgba(5,7,12,.66)",
   "shadow_sm": "0 1px 2px rgba(0,0,0,.35)"
  },
  "consumer-light": {
   "_name": "Quorate Day",
   "bg": "#F6F7FB",
   "surface": "#FFFFFF",
   "surface_2": "#EEF1F7",
   "border": "#DCE1EB",
   "text": "#141924",
   "muted": "#5B6478",
   "accent": "#6A4BF5",
   "accent_2": "#0EA5C6",
   "accent_gradient": "linear-gradient(135deg,#6A4BF5 0%,#0EA5C6 100%)",
   "on_accent": "#FFFFFF",
   "success": "#059669",
   "warning": "#B45309",
   "danger": "#DC2626",
   "info": "#2563EB",
   "glass": "rgba(255,255,255,.75)",
   "shadow": "0 10px 30px rgba(20,25,36,.10)",
   "scheme": "light",
   "accent_text": "#5B3BEA",
   "accent_strong": "#6A4BF5",
   "success_text": "#047354",
   "warning_text": "#9A4A08",
   "danger_text": "#C01D1D",
   "info_text": "#1F5AD6",
   "border_strong": "#838A99",
   "focus": "#6A4BF5",
   "overlay": "rgba(20,25,36,.40)",
   "shadow_sm": "0 1px 2px rgba(20,25,36,.08)"
  },
  "dod-dark": {
   "_name": "Quorate Field",
   "bg": "#0E1113",
   "surface": "#161A1D",
   "surface_2": "#1E2327",
   "border": "#2C3338",
   "text": "#E8EAEC",
   "muted": "#8F969C",
   "accent": "#5B8DEF",
   "accent_2": "#A3A86B",
   "accent_gradient": "linear-gradient(135deg,#5B8DEF 0%,#8FA3B8 100%)",
   "on_accent": "#FFFFFF",
   "success": "#4CAF7A",
   "warning": "#D9A441",
   "danger": "#D9534F",
   "info": "#5B8DEF",
   "glass": "rgba(22,26,29,.85)",
   "shadow": "0 8px 24px rgba(0,0,0,.45)",
   "scheme": "dark",
   "accent_text": "#7BA4F3",
   "accent_strong": "#3E68BF",
   "success_text": "#4CAF7A",
   "warning_text": "#D9A441",
   "danger_text": "#E2726E",
   "info_text": "#7BA4F3",
   "border_strong": "#676E73",
   "focus": "#7BA4F3",
   "overlay": "rgba(4,6,8,.72)",
   "shadow_sm": "0 1px 2px rgba(0,0,0,.45)"
  },
  "dod-light": {
   "_name": "Quorate Field Day",
   "bg": "#F3F4F5",
   "surface": "#FFFFFF",
   "surface_2": "#E9ECEE",
   "border": "#D5DADE",
   "text": "#16191C",
   "muted": "#596168",
   "accent": "#2F6BD8",
   "accent_2": "#6E7440",
   "accent_gradient": "linear-gradient(135deg,#2F6BD8 0%,#5E7286 100%)",
   "on_accent": "#FFFFFF",
   "success": "#2E7D55",
   "warning": "#9A6A12",
   "danger": "#B3261E",
   "info": "#2F6BD8",
   "glass": "rgba(255,255,255,.9)",
   "shadow": "0 8px 24px rgba(22,25,28,.10)",
   "scheme": "light",
   "accent_text": "#2A5FC4",
   "accent_strong": "#2F6BD8",
   "success_text": "#276F4B",
   "warning_text": "#80560D",
   "danger_text": "#B3261E",
   "info_text": "#2A5FC4",
   "border_strong": "#81868B",
   "focus": "#2F6BD8",
   "overlay": "rgba(22,25,28,.45)",
   "shadow_sm": "0 1px 2px rgba(22,25,28,.08)"
  }
 },
 "classification": {
  "_about": "Banner colors (DoD marking practice). Quorate offers only UNCLASSIFIED and CUI: it is not accredited for classified information, and the UI must say so where the level is chosen.",
  "UNCLASSIFIED": {
   "bg": "#007A33",
   "fg": "#FFFFFF"
  },
  "CUI": {
   "bg": "#502B85",
   "fg": "#FFFFFF"
  }
 },
 "editions": {
  "consumer-server": {
   "theme": "consumer-dark",
   "mark": "quorate-mark.svg",
   "name": "Quorate Server"
  },
  "consumer-desktop": {
   "theme": "consumer-dark",
   "mark": "quorate-mark.svg",
   "name": "Quorate Desktop"
  },
  "dod-server": {
   "theme": "dod-dark",
   "mark": "quorate-mark-dod.svg",
   "name": "Quorate DOD Server"
  },
  "dod-desktop": {
   "theme": "dod-dark",
   "mark": "quorate-mark-dod.svg",
   "name": "Quorate DOD Desktop"
  }
 }
};
export default tokens;
