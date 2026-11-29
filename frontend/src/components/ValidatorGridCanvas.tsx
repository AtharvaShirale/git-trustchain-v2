import React, { useEffect, useRef, useState } from "react";
import type { SystemSide } from "../types";

interface ValidatorGridCanvasProps {
  system: SystemSide;
  codes: number[];
  proposerId: number;
  selectedValidatorId: number | null;
  onSelectValidator: (id: number) => void;
}

const COLS = 40;
const ROWS = 25;
const CELL = 11;
const GAP = 3;

// Restrained Midnight & Sand semantic states (no invented hidden types)
const STATE_COLORS: Record<number, string> = {
  0: "#2D3947", // Inactive / pre-join
  1: "#586675", // Offline / unavailable
  2: "#9B6B24", // Missed voting deadline (late)
  3: "#2A7B5B", // On-time YES vote
  4: "#A8423F", // On-time NO vote
  5: "#4A6D8C", // On-time active (empty block)
};

const STATE_LABELS: Record<number, string> = {
  0: "Inactive",
  1: "Offline",
  2: "Late (missed deadline)",
  3: "On-time YES",
  4: "On-time NO",
  5: "On-time (no tx)",
};

export const ValidatorGridCanvas: React.FC<ValidatorGridCanvasProps> = ({
  system,
  codes,
  proposerId,
  selectedValidatorId,
  onSelectValidator,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [showTableView, setShowTableView] = useState(false);
  const [hoveredId, setHoveredId] = useState<number | null>(null);

  const width = COLS * (CELL + GAP) + GAP;
  const height = ROWS * (CELL + GAP) + GAP;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.fillStyle = "#161F29";
    ctx.fillRect(0, 0, width, height);

    for (let i = 0; i < 1000; i++) {
      const col = i % COLS;
      const row = Math.floor(i / COLS);
      const x = GAP + col * (CELL + GAP);
      const y = GAP + row * (CELL + GAP);
      const code = codes[i] ?? 0;

      ctx.fillStyle = STATE_COLORS[code] ?? STATE_COLORS[0];
      ctx.fillRect(x, y, CELL, CELL);

      if (i === proposerId) {
        ctx.strokeStyle = "#B69A68";
        ctx.lineWidth = 2;
        ctx.strokeRect(x - 1, y - 1, CELL + 2, CELL + 2);
      } else if (i === selectedValidatorId || i === hoveredId) {
        ctx.strokeStyle = "#F4F0E8";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(x - 0.5, y - 0.5, CELL + 1, CELL + 1);
      }
    }
  }, [codes, proposerId, selectedValidatorId, hoveredId, width, height]);

  const idFromPointer = (evt: React.MouseEvent<HTMLCanvasElement>): number | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const scaleX = width / rect.width;
    const scaleY = height / rect.height;
    const px = (evt.clientX - rect.left) * scaleX;
    const py = (evt.clientY - rect.top) * scaleY;
    const col = Math.floor((px - GAP) / (CELL + GAP));
    const row = Math.floor((py - GAP) / (CELL + GAP));
    if (col < 0 || col >= COLS || row < 0 || row >= ROWS) return null;
    const idx = row * COLS + col;
    return idx >= 0 && idx < 1000 ? idx : null;
  };

  const counts = [0, 0, 0, 0, 0, 0];
  for (let i = 0; i < codes.length; i++) {
    const c = codes[i] ?? 0;
    if (c >= 0 && c <= 5) counts[c]++;
  }

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8, gap: 8, flexWrap: "wrap" }}>
        <span className="tabular" style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>
          1,000-Validator Grid ({system === "traditional" ? "Traditional PoS" : "TrustChain"})
          {hoveredId !== null && ` | Hover: Validator ${String(hoveredId).padStart(3, "0")} (${STATE_LABELS[codes[hoveredId] ?? 0]})`}
        </span>
        <button
          type="button"
          className="btn btn-outline btn-sm"
          onClick={() => setShowTableView((v) => !v)}
        >
          {showTableView ? "Show Canvas Grid" : "Accessible Summary View"}
        </button>
      </div>

      {!showTableView ? (
        <div className="validator-canvas-wrap">
          <canvas
            ref={canvasRef}
            width={width}
            height={height}
            className="validator-canvas"
            aria-label={`1000 validator participation grid for ${system}`}
            onMouseMove={(e) => setHoveredId(idFromPointer(e))}
            onMouseLeave={() => setHoveredId(null)}
            onClick={(e) => {
              const vid = idFromPointer(e);
              if (vid !== null) onSelectValidator(vid);
            }}
          />
        </div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Observed State</th>
                <th>Validator Count</th>
              </tr>
            </thead>
            <tbody>
              {[3, 4, 2, 1, 5, 0].map((code) => (
                <tr key={code}>
                  <td>{STATE_LABELS[code]}</td>
                  <td className="tabular">{counts[code]}</td>
                </tr>
              ))}
              <tr>
                <td>Selected Slot Proposer</td>
                <td className="mono">
                  <button
                    type="button"
                    className="btn btn-outline btn-sm"
                    onClick={() => onSelectValidator(proposerId)}
                  >
                    Validator {String(proposerId).padStart(3, "0")}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      )}

      <div className="legend-row">
        <span className="legend-item">
          <span className="legend-swatch" style={{ border: "2px solid #B69A68", background: "#161F29" }} />
          Proposer ({String(proposerId).padStart(3, "0")})
        </span>
        <span className="legend-item">
          <span className="legend-swatch" style={{ background: STATE_COLORS[3] }} />
          YES ({counts[3]})
        </span>
        <span className="legend-item">
          <span className="legend-swatch" style={{ background: STATE_COLORS[4] }} />
          NO ({counts[4]})
        </span>
        <span className="legend-item">
          <span className="legend-swatch" style={{ background: STATE_COLORS[2] }} />
          Late ({counts[2]})
        </span>
        <span className="legend-item">
          <span className="legend-swatch" style={{ background: STATE_COLORS[1] }} />
          Offline ({counts[1]})
        </span>
      </div>
    </div>
  );
};
