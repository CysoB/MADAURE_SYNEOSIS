"use client";

import { motion, useReducedMotion } from "motion/react";
import type { ReactNode } from "react";

/** Staggered entrance of panels (disabled with prefers-reduced-motion). */
export function Staggered({ index, children, className }: { index: number; children: ReactNode; className?: string }) {
  const reduced = useReducedMotion();
  return (
    <motion.div
      className={className}
      initial={reduced ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, delay: index * 0.06, ease: "easeOut" }}
    >
      {children}
    </motion.div>
  );
}
