import React from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { FeaturedTimeline } from "../types";

interface ConsensusTimelineChartProps {
  timeline: FeaturedTimeline | null;
  proposerStatus: string;
}

export const ConsensusTimelineChart: React.FC<ConsensusTimelineChartProps> = ({
  timeline,
  proposerStatus,
}) => {
  if (!timeline) {
    return (
      <div className="notice" style={{ minHeight: 205, display: "grid", placeItems: "center" }}>
        <span>
          {proposerStatus === "missed_offline"
            ? "Slot missed because the selected proposer was offline. No block or vote timeline produced."
            : proposerStatus === "empty_always_no"
            ? "Proposer constructed an empty block (0 transactions included). No transaction consensus timeline."
            : "No transaction consensus timeline in this slot (empty mempool or step pending)."}
        </span>
      </div>
    );
  }

  // Downsample sorted arrival curve cleanly (max 100 points) while keeping exact decision boundary
  const totalPts = timeline.reply_ms.length;
  const step = Math.max(1, Math.floor(totalPts / 80));
  const chartData: Array<{ ms: number; yesPct: number; noPct: number }> = [];
  for (let i = 0; i < totalPts; i += step) {
    chartData.push({
      ms: Number(timeline.reply_ms[i].toFixed(1)),
      yesPct: Number((timeline.cum_yes_share[i] * 100).toFixed(2)),
      noPct: Number((timeline.cum_no_share[i] * 100).toFixed(2)),
    });
  }
  if (totalPts > 0) {
    const last = totalPts - 1;
    chartData.push({
      ms: Number(timeline.reply_ms[last].toFixed(1)),
      yesPct: Number((timeline.cum_yes_share[last] * 100).toFixed(2)),
      noPct: Number((timeline.cum_no_share[last] * 100).toFixed(2)),
    });
  }

  const outcomeLabel =
    timeline.outcome === 1 ? "ACCEPTED" : timeline.outcome === 0 ? "REJECTED" : "UNDECIDED";
  const badgeClass =
    timeline.outcome === 1
      ? "badge-accept"
      : timeline.outcome === 0
      ? "badge-reject"
      : "badge-pending";

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8, gap: 8, flexWrap: "wrap" }}>
        <span className="tabular" style={{ fontSize: 12.5, color: "var(--ink-dark)" }}>
          Featured Tx <span className="mono">#{timeline.tx_id}</span> (Account{" "}
          <span className="mono">{String(timeline.sender).padStart(3, "0")}</span> to{" "}
          <span className="mono">{String(timeline.receiver).padStart(3, "0")}</span>,{" "}
          {timeline.amount.toFixed(2)} units)
        </span>
        <span className={`badge ${badgeClass} tabular`}>
          {outcomeLabel} at {timeline.decision_ms.toFixed(1)} ms
        </span>
      </div>

      <div style={{ width: "100%", height: 195 }}>
        <ResponsiveContainer>
          <LineChart data={chartData} margin={{ top: 18, right: 16, left: 0, bottom: 4 }}>
            <CartesianGrid stroke="#E2DACB" strokeDasharray="3 3" />
            <XAxis
              dataKey="ms"
              type="number"
              domain={[0, Math.max(timeline.deadline_ms + 50, timeline.decision_ms + 20)]}
              tick={{ fontSize: 11, fill: "#4B5766" }}
              unit=" ms"
            />
            <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "#4B5766" }} unit="%" width={44} />
            <Tooltip
              formatter={(value: number, name: string) => [`${value.toFixed(2)}%`, name]}
              labelFormatter={(lbl) => `Arrival: ${lbl} ms`}
            />
            <ReferenceLine y={66.67} stroke="#246F52" strokeDasharray="4 4" label={{ value: "2/3 Accept", position: "insideTopLeft", fontSize: 10, fill: "#246F52" }} />
            <ReferenceLine y={33.33} stroke="#A33E3B" strokeDasharray="4 4" label={{ value: "1/3 Reject", position: "insideBottomLeft", fontSize: 10, fill: "#A33E3B" }} />
            <ReferenceLine x={timeline.deadline_ms} stroke="#8F621C" strokeDasharray="3 3" label={{ value: "Deadline D", position: "top", fontSize: 10, fill: "#8F621C" }} />
            <ReferenceLine x={timeline.decision_ms} stroke="#202B38" strokeWidth={1.5} />
            <Line type="stepAfter" dataKey="yesPct" name="Cumulative YES Stake" stroke="#246F52" strokeWidth={2} dot={false} isAnimationActive={false} />
            <Line type="stepAfter" dataKey="noPct" name="Cumulative NO Stake" stroke="#A33E3B" strokeWidth={2} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
};
