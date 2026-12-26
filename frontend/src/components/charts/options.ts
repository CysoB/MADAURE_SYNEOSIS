import type { EChartsCoreOption } from "echarts/core";

import { formatNumber } from "@/lib/format";
import { CHART_HUES, CHART_INK, CHART_STYLE, type Category, category } from "@/lib/taxonomy";

export type Cell = string | number | null;
export type ChartTable = { columns: string[]; rows: Cell[][] };
export type BandPoint = { day: string; value: number | null; mean: number | null; low: number | null; high: number | null };

/** An absent value stays an empty cell. A text that a spreadsheet would run is neutralised. */
export function toCsv({ columns, rows }: ChartTable): string {
  const cell = (value: Cell) => {
    if (value === null) return "";
    if (typeof value === "number") return String(value);
    const text = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
    return `"${text.replaceAll('"', '""')}"`;
  };
  return [columns, ...rows].map((row) => row.map(cell).join(";")).join("\r\n");
}

export const AXIS_LABEL = { color: CHART_INK.axis, fontSize: 12 };
const VALUE_LABEL = { ...AXIS_LABEL, formatter: (n: number) => formatNumber(n) };
export const SPLIT_LINE = { lineStyle: { color: CHART_INK.grid } };
export const TOOLTIP = {
  backgroundColor: CHART_INK.surface,
  borderColor: "rgba(34,211,238,0.35)",
  textStyle: { color: CHART_INK.text, fontSize: 12 },
};
const ZOOM = [
  { type: "inside" },
  { type: "slider", height: 16, bottom: 4, borderColor: "transparent", fillerColor: "rgba(8,145,178,0.2)", textStyle: { color: CHART_INK.axis, fontSize: 12 }, brushSelect: false },
];
const shown = (value: unknown) => (typeof value === "number" ? formatNumber(value, 1) : "aucune donnée");

/** Daily events over the mean (± one standard deviation) of the previous 8 weeks. */
export function bandOption(points: BandPoint[]): EChartsCoreOption {
  const has = points.some((p) => p.mean !== null);
  const line = { type: "line", showSymbol: false, connectNulls: false };
  return {
    grid: { left: 44, right: 118, top: 16, bottom: 52 },
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      formatter: (items: { dataIndex: number }[]) => {
        const p = points[items[0]?.dataIndex ?? 0];
        if (!p) return "";
        const usual = p.mean === null ? "historique insuffisant" : `${shown(p.mean)} (${shown(p.low)} à ${shown(p.high)})`;
        return `${p.day}<br/>Événements : <b>${shown(p.value)}</b><br/>8 semaines précédentes : ${usual}`;
      },
    },
    xAxis: { type: "category", data: points.map((p) => p.day), axisLabel: { ...AXIS_LABEL, formatter: (d: string) => d.slice(5), hideOverlap: true, showMaxLabel: false }, axisLine: SPLIT_LINE },
    yAxis: { type: "value", minInterval: 1, axisLabel: VALUE_LABEL, splitLine: SPLIT_LINE },
    dataZoom: ZOOM,
    series: [
      ...(has
        ? [
            { ...line, name: "bas", stack: "band", silent: true, data: points.map((p) => p.low), lineStyle: { opacity: 0 }, tooltip: { show: false } },
            { ...line, name: "haut", stack: "band", silent: true, data: points.map((p) => (p.high === null || p.low === null ? null : p.high - p.low)), lineStyle: { opacity: 0 }, areaStyle: { color: "rgba(138,155,180,0.18)" } },
            { ...line, name: "Moyenne 8 sem.", data: points.map((p) => p.mean), lineStyle: { width: 2, type: "dashed", color: CHART_INK.axis }, itemStyle: { color: CHART_INK.axis }, endLabel: { show: true, formatter: "Moyenne 8 sem.", ...AXIS_LABEL }, labelLayout: { moveOverlap: "shiftY" } },
          ]
        : []),
      { ...line, name: "Événements", showSymbol: true, symbolSize: 5, data: labelLast(points.map((p) => p.value)), lineStyle: { width: 2, color: CHART_HUES.cyan }, itemStyle: { color: CHART_HUES.cyan }, labelLayout: { moveOverlap: "shiftY" } },
    ],
  };
}

/** Names a series at its last known point; an end label would vanish after a gap. */
function labelLast(values: (number | null)[]) {
  const last = values.reduce<number>((found, v, i) => (v === null ? found : i), -1);
  const label = { show: true, position: "right", distance: 10, formatter: "{a}", color: CHART_INK.text, fontSize: 12 };
  return values.map((value, i) => (i === last ? { value, label } : { value }));
}

export function weeklyOption(weeks: string[], series: { category: string; values: (number | null)[] }[]): EChartsCoreOption {
  return {
    grid: { left: 44, right: 170, top: 16, bottom: 64 },
    tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: shown },
    xAxis: { type: "category", data: weeks, axisLabel: { ...AXIS_LABEL, formatter: (d: string) => d.slice(5), hideOverlap: true, showMaxLabel: false }, axisLine: SPLIT_LINE },
    yAxis: { type: "value", minInterval: 1, axisLabel: VALUE_LABEL, splitLine: SPLIT_LINE },
    dataZoom: ZOOM,
    series: series.map((s) => {
      const style = CHART_STYLE[s.category as Category] ?? CHART_STYLE.other;
      return {
        name: category(s.category).label,
        type: "line",
        data: labelLast(s.values),
        symbol: style.symbol,
        symbolSize: 8,
        lineStyle: { width: 2, color: style.color, type: style.dash },
        itemStyle: { color: style.color },
        labelLayout: { moveOverlap: "shiftY" },
        emphasis: { focus: "series" },
        blur: { lineStyle: { color: CHART_INK.muted, opacity: 0.6 }, itemStyle: { color: CHART_INK.muted, opacity: 0.6 }, label: { opacity: 0.4 } },
      };
    }),
  };
}

/** One measure, one hue: the names on the axis carry identity, values sit at the bar end. */
export function rankedBarOption(rows: { label: string; value: number }[], unit: string): EChartsCoreOption {
  return {
    grid: { left: 8, right: 48, top: 8, bottom: 28, containLabel: true },
    tooltip: { ...TOOLTIP, trigger: "item", valueFormatter: (v: unknown) => `${shown(v)} ${unit}` },
    xAxis: { type: "value", minInterval: 1, axisLabel: VALUE_LABEL, splitLine: SPLIT_LINE },
    yAxis: { type: "category", inverse: true, data: rows.map((r) => r.label), axisLabel: { ...AXIS_LABEL, color: CHART_INK.text }, axisLine: SPLIT_LINE, axisTick: { show: false } },
    dataZoom: rows.length > 10 ? [{ type: "inside", yAxisIndex: 0, endValue: 9, startValue: 0 }] : [],
    series: [
      { type: "bar", data: rows.map((r) => r.value), barMaxWidth: 16, itemStyle: { color: CHART_HUES.cyan, borderRadius: [0, 4, 4, 0] }, label: { show: true, position: "right", color: CHART_INK.text, fontSize: 12 }, emphasis: { focus: "self" }, blur: { itemStyle: { color: CHART_INK.muted, opacity: 0.6 } } },
    ],
  };
}

/** Days nobody collected are `null`: the line stops, it never drops to zero. */
export function dailyOption(days: { day: string; events: number | null }[]): EChartsCoreOption {
  return {
    grid: { left: 44, right: 16, top: 12, bottom: 28 },
    tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: shown },
    xAxis: { type: "category", data: days.map((d) => d.day), axisLabel: { ...AXIS_LABEL, formatter: (d: string) => d.slice(5), hideOverlap: true }, axisLine: SPLIT_LINE },
    yAxis: { type: "value", minInterval: 1, axisLabel: VALUE_LABEL, splitLine: SPLIT_LINE },
    series: [{ name: "Événements", type: "line", connectNulls: false, symbol: "circle", symbolSize: 5, data: days.map((d) => d.events), lineStyle: { width: 2, color: CHART_HUES.cyan }, itemStyle: { color: CHART_HUES.cyan } }],
  };
}

export function tokensOption(days: { day: string; input: number; output: number }[]): EChartsCoreOption {
  const bar = { type: "bar", stack: "t", barMaxWidth: 24, emphasis: { focus: "series" } };
  return {
    grid: { left: 64, right: 16, top: 32, bottom: 52 },
    legend: { top: 0, textStyle: { color: CHART_INK.axis, fontSize: 12 } },
    tooltip: { ...TOOLTIP, trigger: "axis", valueFormatter: shown },
    xAxis: { type: "category", data: days.map((d) => d.day), axisLabel: { ...AXIS_LABEL, hideOverlap: true }, axisLine: SPLIT_LINE },
    yAxis: { type: "value", axisLabel: VALUE_LABEL, splitLine: SPLIT_LINE },
    dataZoom: ZOOM,
    series: [
      { ...bar, name: "Entrée", data: days.map((d) => d.input), itemStyle: { color: CHART_HUES.cyan, borderColor: CHART_INK.surface, borderWidth: 1 } },
      { ...bar, name: "Sortie", data: days.map((d) => d.output), itemStyle: { color: CHART_HUES.violet, borderColor: CHART_INK.surface, borderWidth: 1 } },
    ],
  };
}

/** One measure over time. A missing sample is a hole in the line, never a zero. */
export function timeOption(points: { at: string; value: number | null }[], unit: string): EChartsCoreOption {
  return {
    grid: { left: 52, right: 16, top: 12, bottom: 28 },
    tooltip: {
      ...TOOLTIP,
      trigger: "axis",
      valueFormatter: (v: unknown) => (typeof v === "number" ? `${formatNumber(v)} ${unit}` : "aucune mesure"),
    },
    xAxis: { type: "time", axisLabel: { ...AXIS_LABEL, hideOverlap: true }, axisLine: SPLIT_LINE },
    yAxis: { type: "value", axisLabel: VALUE_LABEL, splitLine: SPLIT_LINE },
    series: [{ type: "line", showSymbol: points.length < 40, connectNulls: false, lineStyle: { width: 2 }, data: points.map((p) => [p.at, p.value]) }],
  };
}
