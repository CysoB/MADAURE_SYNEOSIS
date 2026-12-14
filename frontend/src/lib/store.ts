import { create } from "zustand";

export type Locale = "fr" | "en";

type UiState = {
  questionOpen: boolean;
  paletteOpen: boolean;
  sidebarCollapsed: boolean;
  live: boolean;
  locale: Locale;
  setQuestionOpen: (open: boolean) => void;
  toggleQuestion: () => void;
  setPaletteOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setLive: (live: boolean) => void;
  setLocale: (locale: Locale) => void;
};

export const useUi = create<UiState>((set) => ({
  questionOpen: false,
  paletteOpen: false,
  sidebarCollapsed: false,
  live: false,
  locale: "fr",
  setQuestionOpen: (questionOpen) => set({ questionOpen }),
  toggleQuestion: () => set((s) => ({ questionOpen: !s.questionOpen })),
  setPaletteOpen: (paletteOpen) => set({ paletteOpen }),
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
  setLive: (live) => set({ live }),
  setLocale: (locale) => {
    if (typeof window !== "undefined") window.localStorage.setItem("synoesis.locale", locale);
    document.documentElement.lang = locale;
    set({ locale });
  },
}));
