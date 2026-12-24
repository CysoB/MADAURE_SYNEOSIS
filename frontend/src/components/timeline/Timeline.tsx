"use client";

import { BarChart, LineChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { Pause, Play, Radio, Rewind } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button, Kbd } from "@/components/ui/primitives";
import type { Schemas } from "@/lib/api";
import { CORPUS_START } from "@/lib/corpus";
import { formatUtc } from "@/lib/format";
import { cn } from "@/lib/utils";

echarts.use([BarChart, LineChart, GridComponent, DataZoomComponent, TooltipComponent, CanvasRenderer]);

const SPEEDS = [1, 2, 4, 8, 16] as const;

type Props = {
  bins: Schemas["HistogramBin"][];
  from: Date | null;
  to: Date | null;
  onWindow: (from: Date | null, to: Date | null) => void;
  dateField: "event" | "published";
  onDateField: (field: "event" | "published") => void;
  live: boolean;
  onLive: (live: boolean) => void;
};

export function Timeline({ bins, from, to, onWindow, dateField, onDateField, live, onLive }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const programmatic = useRef(false);
  const onWindowRef = useRef(onWindow);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const times = bins.map((b) => Date.parse(b.start));
  const min = CORPUS_START.getTime();
  const max = Math.max(times.length ? Math.max(...times) + 86400_000 : Date.now(), Date.now());

  useEffect(() => {
    onWindowRef.current = onWindow;
  }, [onWindow]);

  useEffect(() => {
    if (!el.current) return;
    const instance = echarts.init(el.current, undefined, { renderer: "canvas" });
    chart.current = instance;
    let timer: ReturnType<typeof setTimeout> | undefined;
    instance.on("datazoom", () => {
      if (programmatic.current) return;
      const zoom = (instance.getOption().dataZoom as { startValue?: number; endValue?: number }[])[0];
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (zoom?.startValue !== undefined && zoom.endValue !== undefined) {
          onWindowRef.current(new Date(zoom.startValue), new Date(zoom.endValue));
        }
      }, 250);
    });
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(el.current);
    return () => {
      clearTimeout(timer);
      observer.disconnect();
      instance.dispose();
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption({
      animation: false,
      grid: { left: 8, right: 8, top: 6, bottom: 34 },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#0A0F1B",
        borderColor: "rgba(34,211,238,0.35)",
        textStyle: { color: "#E6EDF7", fontFamily: "var(--font-geist-mono)", fontSize: 11 },
      },
      xAxis: {
        type: "time",
        min,
        max,
        axisLine: { lineStyle: { color: "rgba(34,211,238,0.2)" } },
        axisLabel: { color: "#8A9BB4", fontSize: 12 },
        splitLine: { show: false },
      },
      yAxis: { type: "value", show: false },
      series: [
        {
          name: "Majeurs",
          type: "bar",
          stack: "events",
          data: bins.map((b) => [Date.parse(b.start), b.major ?? 0]),
          itemStyle: { color: "#22D3EE" },
          barMaxWidth: 14,
        },
        {
          name: "Secondaires",
          type: "bar",
          stack: "events",
          data: bins.map((b) => [Date.parse(b.start), Math.max(0, b.count - (b.major ?? 0))]),
          itemStyle: { color: "rgba(34,211,238,0.28)" },
          barMaxWidth: 14,
        },
        {
          name: "Moyenne des 8 semaines précédentes",
          type: "line",
          showSymbol: false,
          data: bins.map((b) => [Date.parse(b.start), b.mean ?? null]),
          lineStyle: { width: 2, type: "dashed", color: "#8A9BB4" },
          itemStyle: { color: "#8A9BB4" },
        },
      ],
      dataZoom: [
        {
          type: "slider",
          height: 20,
          bottom: 6,
          borderColor: "rgba(34,211,238,0.2)",
          fillerColor: "rgba(34,211,238,0.12)",
          handleStyle: { color: "#22D3EE" },
          textStyle: { color: "#8A9BB4", fontSize: 12 },
          dataBackground: { lineStyle: { opacity: 0 }, areaStyle: { opacity: 0 } },
        },
        { type: "inside" },
      ],
    });
  }, [bins, min, max]);

  // External window (URL) -> brush.
  useEffect(() => {
    if (!chart.current) return;
    programmatic.current = true;
    chart.current.dispatchAction({
      type: "dataZoom",
      startValue: from?.getTime() ?? min,
      endValue: to?.getTime() ?? max,
    });
    programmatic.current = false;
  }, [from, to, min, max]);

  // Playback: the window slides forward; stops at the end of the data.
  useEffect(() => {
    if (!playing) return;
    const id = setInterval(() => {
      const start = from?.getTime() ?? min;
      const end = to?.getTime() ?? Math.min(max, min + (max - min) / 5);
      const width = Math.max(end - start, 3600_000);
      const step = (width / 8) * speed;
      if (end + step > max) {
        setPlaying(false);
        onWindowRef.current(new Date(max - width), new Date(max));
        return;
      }
      onWindowRef.current(new Date(start + step), new Date(end + step));
    }, 600);
    return () => clearInterval(id);
  }, [playing, speed, from, to, min, max]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (e.code !== "Space" || live || target?.closest("input, textarea, select, button, [contenteditable]")) return;
      e.preventDefault();
      setPlaying((p) => !p);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [live]);

  const rewind = () => {
    const width = (to?.getTime() ?? max) - (from?.getTime() ?? min);
    onWindow(new Date(min), new Date(min + Math.max(width, 3600_000)));
  };

  return (
    <div className="panel flex flex-col gap-1 px-3 pt-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <div className="flex rounded-lg border border-line p-0.5" role="group" aria-label="Mode">
          <button
            className={cn("rounded-md px-2 py-0.5", !live && "bg-cyan/15 text-cyan")}
            onClick={() => onLive(false)}
          >
            Historique
          </button>
          <button
            className={cn("flex items-center gap-1 rounded-md px-2 py-0.5", live && "bg-green/15 text-green")}
            onClick={() => onLive(true)}
          >
            <Radio className="size-3" /> Live
          </button>
        </div>
        <Button tone="ghost" onClick={rewind} disabled={live} aria-label="Retour au début">
          <Rewind className="size-3.5" />
        </Button>
        <Button
          tone="primary"
          onClick={() => setPlaying((p) => !p)}
          disabled={live}
          aria-label={playing ? "Pause" : "Lecture"}
        >
          {playing ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
        </Button>
        <select
          className="rounded-md border border-line bg-raised px-1.5 py-0.5 font-mono text-[11px]"
          value={speed}
          onChange={(e) => setSpeed(Number(e.target.value) as (typeof SPEEDS)[number])}
          aria-label="Vitesse"
        >
          {SPEEDS.map((s) => (
            <option key={s} value={s}>
              ×{s}
            </option>
          ))}
        </select>
        <span className="font-mono text-[11px] text-muted">
          {from ? formatUtc(from.toISOString()) : "début"} → {to ? formatUtc(to.toISOString()) : "maintenant"}
        </span>
        <label className="ml-auto flex items-center gap-1.5 text-muted">
          Date de référence
          <select
            className="rounded-md border border-line bg-raised px-1.5 py-0.5 text-[11px]"
            value={dateField}
            onChange={(e) => onDateField(e.target.value as "event" | "published")}
          >
            <option value="event">de l&apos;événement</option>
            <option value="published">de publication</option>
          </select>
        </label>
        <span className="hidden items-center gap-2 text-[10px] text-faint md:inline-flex">
          <span className="inline-block size-2 rounded-sm bg-cyan" /> majeurs
          <span className="inline-block size-2 rounded-sm bg-cyan/30" /> secondaires
        </span>
        <span className="hidden text-faint lg:inline">
          <Kbd>Espace</Kbd> lecture
        </span>
      </div>
      <div ref={el} className="h-24 w-full" />
    </div>
  );
}
