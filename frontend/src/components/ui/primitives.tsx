"use client";

import { Tooltip as T } from "radix-ui";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export type Tone = "cyan" | "violet" | "amber" | "red" | "green" | "muted";

const TONES: Record<Tone, string> = {
  cyan: "text-cyan border-cyan/40 bg-cyan/10",
  violet: "text-violet-text border-violet/40 bg-violet/10",
  amber: "text-amber border-amber/40 bg-amber/10",
  red: "text-red border-red/40 bg-red/10",
  green: "text-green border-green/40 bg-green/10",
  muted: "text-muted border-line bg-raised",
};

export function Badge({ tone = "muted", children, className, title }: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 font-mono text-[11px] leading-none whitespace-nowrap",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Panel({ title, actions, children, className, live }: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  live?: boolean;
}) {
  return (
    <section className={cn("panel flex min-h-0 flex-col", live && "glow", className)}>
      {title !== undefined && (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2">
          <h2 className="flex items-center gap-2 text-xs font-medium tracking-wide text-muted uppercase">
            {live && <span className="live-dot" aria-hidden />}
            {title}
          </h2>
          {actions}
        </header>
      )}
      <div className="min-h-0 flex-auto">{children}</div>
    </section>
  );
}

/** External links never carry the opener or the referrer. */
export function ExternalLink({ href, children, className }: {
  href: string;
  children: ReactNode;
  className?: string;
}) {
  const safe = /^https?:\/\//i.test(href) ? href : undefined;
  if (!safe) return <span className={className}>{children}</span>;
  return (
    <a
      href={safe}
      target="_blank"
      rel="noopener noreferrer"
      className={cn("underline decoration-line-strong underline-offset-2 hover:text-cyan", className)}
    >
      {children}
    </a>
  );
}

export function Tip({ content, children }: { content: ReactNode; children: ReactNode }) {
  return (
    <T.Root delayDuration={150}>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content
          sideOffset={6}
          className="panel z-50 max-w-sm border-line-strong bg-surface-solid/95 px-3 py-2 text-xs text-fg shadow-xl"
        >
          {content}
        </T.Content>
      </T.Portal>
    </T.Root>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="rounded border border-line bg-raised px-1.5 py-0.5 font-mono text-[10px] text-muted">
      {children}
    </kbd>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="px-3 py-6 text-center text-sm text-muted">{children}</p>;
}

export function Button({ className, tone = "default", ...props }: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  tone?: "default" | "primary" | "ghost";
}) {
  return (
    <button
      type="button"
      {...props}
      className={cn(
        "inline-flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-cyan",
        tone === "primary" && "border-cyan/60 bg-cyan/15 text-cyan hover:bg-cyan/25",
        tone === "default" && "border-line bg-raised text-fg hover:border-line-strong",
        tone === "ghost" && "border-transparent text-muted hover:text-fg",
        className,
      )}
    />
  );
}
