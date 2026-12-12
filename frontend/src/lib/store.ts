import { create } from "zustand";

type UiState = {
  questionOpen: boolean;
  paletteOpen: boolean;
  sidebarCollapsed: boolean;
  live: boolean;
  setQuestionOpen: (open: boolean) => void;
  toggleQuestion: () => void;
  setPaletteOpen: (open: boolean) => void;
  toggleSidebar: () => void;
  setLive: (live: boolean) => void;
};

export const useUi = create<UiState>((set) => ({
  questionOpen: false,
  paletteOpen: false,
  sidebarCollapsed: false,
  live: false,
  setQuestionOpen: (questionOpen) => set({ questionOpen }),
  toggleQuestion: () => set((s) => ({ questionOpen: !s.questionOpen })),
  setPaletteOpen: (paletteOpen) => set({ paletteOpen }),
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
  setLive: (live) => set({ live }),
}));
