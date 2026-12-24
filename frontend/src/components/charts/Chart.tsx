"use client";

import { BarChart, LineChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { LabelLayout } from "echarts/features";
import { CanvasRenderer } from "echarts/renderers";
import { Download, Maximize2, Minimize2, Table2 } from "lucide-react";
import { useReducedMotion } from "motion/react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { Button, Panel } from "@/components/ui/primitives";
import { formatNumber } from "@/lib/format";
import { CHART_INK } from "@/lib/taxonomy";

import { type ChartTable, toCsv } from "./options";

echarts.use([BarChart, LineChart, DataZoomComponent, GridComponent, LegendComponent, TooltipComponent, LabelLayout, CanvasRenderer]);

function download(name: string, url: string) {
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
}

/** Every chart has axes, a tooltip, a table view, full screen, and PNG / CSV export. */
export function ChartPanel({ title, option, table, height = 280, note, onPick }: {
  title: string;
  option: echarts.EChartsCoreOption;
  table: ChartTable;
  height?: number;
  note?: ReactNode;
  onPick?: (index: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const pick = useRef(onPick);
  const [full, setFull] = useState(false);
  const [asTable, setAsTable] = useState(false);
  const reduced = useReducedMotion();

  useEffect(() => {
    pick.current = onPick;
  }, [onPick]);

  useEffect(() => {
    if (!el.current) return;
    const instance = echarts.init(el.current);
    chart.current = instance;
    instance.on("click", (event) => pick.current?.(event.dataIndex));
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(el.current);
    const onFull = () => setFull(document.fullscreenElement === box.current);
    document.addEventListener("fullscreenchange", onFull);
    return () => {
      document.removeEventListener("fullscreenchange", onFull);
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, [asTable]);

  useEffect(() => {
    const fontFamily = getComputedStyle(document.body).fontFamily;
    chart.current?.setOption({ animation: !reduced, animationDuration: 300, textStyle: { fontFamily }, ...option }, true);
  }, [option, reduced, asTable]);

  const name = title.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  const csv = () => {
    const url = URL.createObjectURL(new Blob(["\ufeff", toCsv(table)], { type: "text/csv;charset=utf-8" }));
    download(`${name}.csv`, url);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const png = () => {
    const url = chart.current?.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: CHART_INK.surface });
    if (url) download(`${name}.png`, url);
  };
  return (
    <div ref={box} className={full ? "h-full bg-bg p-4" : undefined}>
      <Panel
        title={title}
        className={full ? "h-full" : undefined}
        actions={
          <div className="flex gap-0.5">
            <Button tone="ghost" onClick={() => setAsTable((v) => !v)} aria-pressed={asTable} title="Voir les valeurs en tableau">
              <Table2 className="size-3.5" /> Tableau
            </Button>
            <Button tone="ghost" onClick={png} disabled={asTable} title="Exporter l'image"><Download className="size-3.5" /> PNG</Button>
            <Button tone="ghost" onClick={csv} title="Exporter les valeurs"><Download className="size-3.5" /> CSV</Button>
            <Button
              tone="ghost"
              aria-label={full ? "Quitter le plein écran" : "Plein écran"}
              onClick={() => void (full ? document.exitFullscreen() : box.current?.requestFullscreen())}
            >
              {full ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
            </Button>
          </div>
        }
      >
        {asTable ? (
          <div key="table" className="overflow-auto p-3" style={{ maxHeight: full ? "80vh" : height }}>
            <table className="w-full text-xs">
              <thead className="text-left text-muted">
                <tr>{table.columns.map((c) => <th key={c} className="px-2 py-1 font-medium">{c}</th>)}</tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {table.rows.map((row, i) => (
                  <tr key={i} className="border-t border-line/60">
                    {row.map((cell, j) => <td key={j} className="px-2 py-1">{typeof cell === "string" ? cell : formatNumber(cell, 2)}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div key="plot" ref={el} role="img" aria-label={title} data-testid="chart" className="w-full" style={{ height: full ? "82vh" : height }} />
        )}
        {note && <p className="px-3 pb-2 text-[11px] text-muted">{note}</p>}
      </Panel>
    </div>
  );
}
