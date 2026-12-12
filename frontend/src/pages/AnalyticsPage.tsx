import { useState } from "react";
import { Chart, Legend, Plot, YGrid } from "../components/ResearchChart";
import type { Series } from "../components/ResearchChart";
import {
  accuracy, consensus, distribution, finalHonestLabel, models, proposer,
  proposerOverall, proposerReduction, quorum, roundTicks, systems, trust, trustFloor,
} from "./analyticsData";
import "../styles/analytics.css";

const percentTicks = [0, 25, 50, 75, 100];
const percent = (value: number) => value + "%";
const precisePercent = (value: number) => value.toFixed(2) + "%";
const left = 43;
const bottom = 217;
const yPercent = (value: number) => bottom - 1.74 * value;

function Proposers() {
  return <Chart title="Biased Validator Proposer Selection">
    <Legend series={systems} />
    <Plot label="Biased validator proposer selections by research transaction batch" height={276}>
      {(width, hit) => {
        const end = width - 16;
        const x = (index: number) => left + (end - left) * index / (proposer.length - 1);
        return <>
          <YGrid start={left} end={end} y={yPercent} ticks={percentTicks} format={percent} />
          {proposer.map(([batch], index) => <text className="chart-axis" key={batch} x={x(index)}
            y={235 + (width < 460 ? index % 2 * 13 : 0)} textAnchor="middle">{batch}</text>)}
          <text className="chart-axis-title" x={(left + end) / 2} y={270} textAnchor="middle">Research transaction batch</text>
          {systems.map((series, index) => {
            const column = index === 0 ? 1 : 2;
            return <g key={series.label}>
              <polyline className="chart-series" stroke={series.color} points={proposer.map((row, i) =>
                x(i) + "," + yPercent(row[column])).join(" ")} />
              <text className="chart-label-halo" x={end - 2} y={yPercent(proposer[proposer.length - 1][column]) - 14} textAnchor="end">
                {series.label} overall {proposerOverall[index]}
              </text>
              {proposer.map((row, i) => <g key={row[0]} {...hit(x(i), yPercent(row[column]), row[0] + " · " + series.label, row[column].toFixed(3) + "%")}>
                <circle className="chart-hit" cx={x(i)} cy={yPercent(row[column])} r={10} />
                <circle className="chart-point" cx={x(i)} cy={yPercent(row[column])} r={3.5} fill={series.color} />
              </g>)}
            </g>;
          })}
        </>;
      }}
    </Plot>
    <p className="chart-note">Consecutive 100,000-transaction batches. Overall relative reduction {proposerReduction}.</p>
  </Chart>;
}

interface Group { label: string; values: readonly number[] }

function GroupedBars({ groups, series, axis, threshold }: {
  groups: readonly Group[]; series: readonly Series[]; axis: string; threshold?: number;
}) {
  const yBar = (value: number) => bottom - 1.59 * value;
  return <>
    <Legend series={series} />
    <Plot label={axis} height={276}>
      {(width, hit) => {
        const end = width - 12;
        const slot = (end - left) / groups.length;
        const spacing = Math.min(59, (slot - 6) / series.length);
        const barWidth = Math.max(1, spacing * .76);
        return <>
          <text className="chart-axis-title" x={left} y={14}>{axis}</text>
          <YGrid start={left} end={end} y={yBar} ticks={percentTicks} format={percent} />
          {groups.map(({ label, values }, group) => {
            const center = left + slot * (group + .5);
            const words = label.split(" ");
            const lines = slot < 139 && words.length > 1 ? [words.slice(0, -1).join(" "), words[words.length - 1]] : [label];
            return <g key={label}>
              {values.map((value, index) => {
                const x = center + (index - (series.length - 1) / 2) * spacing;
                const y = yBar(value);
                const stagger = spacing < 42 && values.some((other, i) => i !== index &&
                  Math.abs(i - index) * spacing < 42 && Math.abs(value - other) < 9);
                const textY = y - 6 - (stagger ? index % 2 * 16 : 0);
                return <g key={series[index].label} {...hit(x, y, label + " · " + series[index].label, precisePercent(value))}>
                  <rect fill={series[index].color} x={x - barWidth / 2} y={y} width={barWidth} height={bottom - y} />
                  <rect className="chart-hit" x={x - spacing / 2} y={textY - 10} width={spacing} height={Math.max(20, y - textY + 10)} />
                  <text className="chart-value" x={x} y={textY} textAnchor="middle">{precisePercent(value)}</text>
                </g>;
              })}
              <text className="chart-axis" x={center} y={238} textAnchor="middle">
                {lines.map((line, i) => <tspan key={line} x={center} dy={i ? 13 : 0}>{line}</tspan>)}
              </text>
            </g>;
          })}
          {threshold !== undefined && <g pointerEvents="none">
            <line className="chart-threshold" x1={left} x2={end} y1={yBar(threshold)} y2={yBar(threshold)} />
            {width < 480 ? <>
              <line className="chart-threshold" x1={left} x2={left + 15} y1={269} y2={269} />
              <text className="chart-reference" x={left + 21} y={272}>66.67% quorum threshold</text>
            </> : <text className="chart-reference chart-label-halo" x={end - 2} y={yBar(threshold) + 13} textAnchor="end">66.67% quorum threshold</text>}
          </g>}
        </>;
      }}
    </Plot>
  </>;
}

function Distribution() {
  return <Chart title="Validator Voting Power Distribution">
    <Legend series={systems} />
    <Plot label="Normalized voting power by validator category" height={276}>
      {(width, hit) => {
        const start = 87;
        const end = width - 52;
        const scale = (value: number) => start + (end - start) * value / 100;
        return <>
          {percentTicks.map(tick => <g key={tick} aria-hidden="true">
            <line className="chart-gridline" x1={scale(tick)} x2={scale(tick)} y1={10} y2={239} />
            <text className="chart-axis" x={scale(tick)} y={256} textAnchor="middle">{percent(tick)}</text>
          </g>)}
          {distribution.map(({ label, count, values }, group) => {
            const base = 16 + group * 57;
            return <g key={label}>
              <text className="chart-axis" x={start - 8} y={base + 15} textAnchor="end">{label}</text>
              <text className="chart-axis" x={start - 8} y={base + 29} textAnchor="end">{count} validators</text>
              {values.map((value, i) => {
                const y = base + i * 19;
                return <g key={systems[i].label} {...hit(scale(value), y, label + " · " + systems[i].label, precisePercent(value))}>
                  <rect fill={systems[i].color} x={start} y={y} width={scale(value) - start} height={13} />
                  <rect className="chart-hit" x={start} y={y - 3} width={scale(value) - start + 44} height={19} />
                  <text className="chart-value" x={scale(value) + 5} y={y + 10}>{precisePercent(value)}</text>
                </g>;
              })}
            </g>;
          })}
        </>;
      }}
    </Plot>
    <p className="chart-note">Normalized voting power across displayed categories, excluding offline and slow validators.</p>
  </Chart>;
}

function TrustEvolution() {
  const [hidden, setHidden] = useState<string[]>([]);
  const visible = trust.filter(series => !hidden.includes(series.label));
  const points = visible.flatMap(series => [...series.points]).filter(([round, value], index, all) =>
    all.findIndex(([r, v]) => r === round && v === value) === index);
  const pointLabel = (round: number, value: string) => round.toLocaleString("en") + " \u00b7 " +
    visible.filter(series => series.points.some(([r, v]) => r === round && v === value)).map(series => series.label).join(" / ");
  return <Chart title="Validator Trust Evolution" wide
    about="The preceding warm-up period contained 13 invalid acceptances. The plot shows only the reported checkpoints.">
    <Legend series={trust} hidden={hidden} toggle={label => setHidden(current =>
      current.includes(label) ? current.filter(item => item !== label) : [...current, label])} />
    <Plot label="Effective trust at selected transaction rounds on a logarithmic scale" height={284}>
      {(width, hit) => {
        const end = width - 24;
        const x = (round: number) => left + (end - left) * Math.log(round / 10000) / Math.log(1010000 / 10000);
        const y = (value: number) => 222 - value * 179;
        return <>
          <text className="chart-axis-title" x={left} y={14}>Effective trust score</text>
          <YGrid start={left} end={end} y={y} ticks={[0, .25, .5, .75, 1]} format={String} />
          {roundTicks.map(([round, label]) => <text className="chart-axis" key={round} x={x(round)} y={242} textAnchor="middle">{label}</text>)}
          <text className="chart-axis-title" x={(left + end) / 2} y={270} textAnchor="middle">Transaction round (log scale)</text>
          {visible.map(series => <polyline key={series.label} className="chart-series" stroke={series.color}
            points={series.points.map(([round, value]) => x(round) + "," + y(Number(value))).join(" ")} />)}
          <line className="chart-threshold" x1={left} x2={end} y1={y(trustFloor)} y2={y(trustFloor)} />
          <text className="chart-reference chart-label-halo" x={(left + end) / 2} y={y(trustFloor) - 8} textAnchor="middle">0.05 minimum trust floor</text>
          {visible.map(series => <g key={series.label}>
            {series.points.map(([round, value]) => {
              const px = x(round);
              const py = y(Number(value));
              const nearby = points.filter(([r, v]) => (r !== round || v !== value) &&
                Math.hypot(x(r) - px, y(Number(v)) - py) <= 32)
                .map(([r, v]) => ({ label: pointLabel(r, v), value: v }));
              return <g key={round} {...hit(px, py, pointLabel(round, value), value, nearby)}>
                <circle className="chart-hit" cx={px} cy={py} r={16} />
                <circle className="chart-point" cx={px} cy={py} r={series.label === "Biased" ? 4.5 : 3.5} fill={series.color} />
              </g>;
            })}
          </g>)}
          {!hidden.includes("Honest") && <text className="chart-label-halo" x={end} y={y(.998097) - 10} textAnchor="end">{finalHonestLabel}</text>}
        </>;
      }}
    </Plot>
    <p className="chart-note">Selected, partly rounded trust checkpoints from round 10,000 onward.</p>
  </Chart>;
}

export default function AnalyticsPage() {
  return <div className="container bank-page analytics-page">
    <h1 className="section-heading">Analytics</h1>
    <div className="analytics-grid">
      <Proposers />
      <Chart title="Consensus Voting Power">
        <GroupedBars groups={consensus} series={systems} axis="Mean YES weight among decided votes (%)" threshold={quorum} />
      </Chart>
      <TrustEvolution />
      <Distribution />
      <Chart title="Machine Learning Performance"
        about="Archived test results and retrospective live-data evaluations use different evaluation regimes. Live evaluation windows may overlap with training data.">
        <GroupedBars groups={accuracy} series={models} axis="Classification accuracy (%)" />
      </Chart>
    </div>
    <p className="analytics-source">Source: Reported results from the completed research experiment.</p>
  </div>;
}
