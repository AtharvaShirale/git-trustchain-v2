import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode, SVGProps } from "react";
import { Info } from "lucide-react";

export interface Series { label: string; color: string }
interface Reading { label: string; value: string }
interface Tip extends Reading { x: number; y: number; nearby: readonly Reading[] }
type Hit = (x: number, y: number, label: string, value: string, nearby?: readonly Reading[]) => SVGProps<SVGGElement>;

export function Plot({ label, height, children }: {
  label: string; height: number; children: (width: number, hit: Hit) => ReactNode;
}) {
  const node = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(540);
  const [tip, setTip] = useState<Tip>();
  useEffect(() => {
    const element = node.current!;
    const resize = new ResizeObserver(([entry]) => {
      const measured = Math.round(entry.contentRect.width);
      if (measured > 0) setWidth(Math.max(180, measured));
    });
    resize.observe(element);
    return () => resize.disconnect();
  }, []);

  const hit: Hit = (x, y, label, value, nearby = []) => {
    const item = { x, y, label, value, nearby };
    return {
      tabIndex: 0, role: "button", className: "chart-mark", "aria-label": label + ": " + value,
      onPointerEnter: event => { if (event.pointerType === "mouse") setTip(item); },
      onPointerLeave: event => { if (event.pointerType === "mouse") setTip(undefined); },
      onFocus: () => setTip(item),
      onBlur: () => setTip(undefined),
      onClick: () => setTip(item),
      onKeyDown: event => {
        if (event.key === "Escape") setTip(undefined);
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          setTip(item);
        }
      },
    };
  };

  return <div className="chart-plot" ref={node} onPointerDown={event => {
    if (!(event.target instanceof Element && event.target.closest(".chart-mark"))) setTip(undefined);
  }}>
    <svg width="100%" height={height} viewBox={"0 0 " + width + " " + height} aria-label={label} role="group">
      {children(width, hit)}
    </svg>
    {tip && <div className={"chart-tip" + (tip.nearby.length ? " chart-tip-group" : "")} role="tooltip" style={{
      left: Math.max(5, Math.min(tip.x - 82, width - (tip.nearby.length ? 225 : 169))),
      top: tip.y >= 64 ? tip.y - 10 : tip.y + 12,
      transform: tip.y >= 64 ? "translateY(-100%)" : undefined,
    }}><span>{tip.label}</span><strong>{tip.value}</strong>
      {tip.nearby.length > 0 && <ul>{tip.nearby.map(item =>
        <li key={item.label}><span>{item.label}</span><b>{item.value}</b></li>
      )}</ul>}
    </div>}
  </div>;
}

export function Chart({ title, about, wide, children }: {
  title: string; about?: string; wide?: boolean; children: ReactNode;
}) {
  const id = useId();
  const [show, setShow] = useState(false);
  return <section className={"panel research-chart" + (wide ? " research-chart-wide" : "")} aria-labelledby={id}>
    <div className="chart-header">
      <h2 id={id}>{title}</h2>
      {about && <div className="chart-info" onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setShow(false);
      }}>
        <button type="button" aria-label={"About " + title} aria-expanded={show}
          onClick={() => setShow(!show)} onKeyDown={event => { if (event.key === "Escape") setShow(false); }}><Info size={16} /></button>
        <p className={show ? "info-open" : undefined} role="tooltip">{about}</p>
      </div>}
    </div>
    {children}
  </section>;
}

export function Legend({ series, hidden, toggle }: {
  series: readonly Series[]; hidden?: readonly string[]; toggle?: (label: string) => void;
}) {
  return <ul className="chart-legend" aria-label="Chart legend">{series.map(item => {
    const label = <><i style={{ background: item.color }} />{item.label}</>;
    return <li key={item.label}>{toggle ? <button type="button"
      aria-pressed={!hidden?.includes(item.label)} onClick={() => toggle(item.label)}>{label}</button> : label}</li>;
  })}</ul>;
}

export function YGrid({ start, end, y, ticks, format }: {
  start: number; end: number; y: (value: number) => number;
  ticks: readonly number[]; format: (value: number) => string;
}) {
  return <g aria-hidden="true">{ticks.map(value => <g key={value}>
    <line className="chart-gridline" x1={start} x2={end} y1={y(value)} y2={y(value)} />
    <text className="chart-axis" x={start - 5} y={y(value) + 3} textAnchor="end">{format(value)}</text>
  </g>)}</g>;
}
