import React, { useCallback, useEffect, useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, CartesianGrid } from "recharts";
import { api } from "../api/client";
import type { SystemSide, ValidatorDetail, ValidatorRow } from "../types";

export const ValidatorsPage: React.FC = () => {
  const [system, setSystem] = useState<SystemSide>("trustchain");
  const [search, setSearch] = useState("");
  const [region, setRegion] = useState("all");
  const [sortBy, setSortBy] = useState("proposer_weight");
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<ValidatorRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ValidatorDetail | null>(null);

  const loadList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.validators({
        system,
        search,
        region,
        sort_by: sortBy,
        descending: true,
        page,
        page_size: 25,
      });
      setRows(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load validators");
    } finally {
      setLoading(false);
    }
  }, [system, search, region, sortBy, page]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  const inspectRow = async (vid: number) => {
    try {
      const d = await api.validatorDetail(vid, system);
      setSelected(d);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load validator details");
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / 25));

  return (
    <div className="container">
      <h1 className="section-heading">Validator Explorer</h1>
      <p className="section-sub">
        Public stake, observed window participation, two-step company bias evidence, and proposer
        weights across all 1,000 simulated validators. Private ground-truth types are strictly excluded.
      </p>

      <div className="panel" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
            <select
              className="select-light"
              aria-label="System selector"
              value={system}
              onChange={(e) => {
                setSystem(e.target.value as SystemSide);
                setPage(1);
              }}
            >
              <option value="trustchain">TrustChain Policy</option>
              <option value="traditional">Traditional PoS</option>
            </select>

            <input
              type="text"
              className="input-light"
              style={{ minWidth: 230 }}
              placeholder="Search Validator ID (e.g. 042)"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
            />

            <select
              className="select-light"
              aria-label="Region filter"
              value={region}
              onChange={(e) => {
                setRegion(e.target.value);
                setPage(1);
              }}
            >
              <option value="all">All Regions</option>
              {[0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((r) => (
                <option key={r} value={String(r)}>
                  Region {r}
                </option>
              ))}
            </select>

            <select
              className="select-light"
              aria-label="Sort field"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
            >
              <option value="proposer_weight">Sort: Proposer Weight</option>
              <option value="raw_stake">Sort: Raw Stake</option>
              <option value="effective_trust">Sort: Effective Trust</option>
              <option value="p_bad">Sort: Predicted Unreliability</option>
              <option value="observed_bias_score_max">Sort: Bias Score Max</option>
              <option value="observed_uptime">Sort: Observed Uptime</option>
            </select>
          </div>

          <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadList()}>
            Refresh
          </button>
        </div>
      </div>

      {error && <div className="notice notice-error" style={{ marginBottom: 14 }}>{error}</div>}

      <div className={selected ? "grid-2" : ""}>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Validators ({total} matching)</h2>
            <span className="tabular" style={{ fontSize: 12.5, color: "var(--ink-dark-muted)" }}>
              Page {page} of {totalPages}
            </span>
          </div>

          {loading ? (
            <div className="notice">Loading validators...</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Region</th>
                    <th>Raw Stake</th>
                    <th>P(unreliable)</th>
                    <th>Effective Trust</th>
                    <th>Proposer Weight</th>
                    <th>Prob %</th>
                    <th>Obs. Uptime</th>
                    <th>Bias Max</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr
                      key={r.validator_id}
                      className="clickable"
                      onClick={() => void inspectRow(r.validator_id)}
                    >
                      <td className="mono">{r.label}</td>
                      <td className="tabular">R{r.region}</td>
                      <td className="tabular">{r.raw_stake.toFixed(1)}</td>
                      <td className="tabular">
                        {r.p_bad !== null ? r.p_bad.toFixed(3) : "—"}
                        {r.is_prior && system === "trustchain" ? " (prior)" : ""}
                      </td>
                      <td className="tabular">{r.effective_trust.toFixed(4)}</td>
                      <td className="tabular">{r.proposer_weight.toFixed(1)}</td>
                      <td className="tabular">{(r.selection_probability * 100).toFixed(3)}%</td>
                      <td className="tabular">{r.observed_uptime !== null ? r.observed_uptime.toFixed(3) : "—"}</td>
                      <td className="tabular">
                        {r.observed_bias_score_max !== null ? r.observed_bias_score_max.toFixed(2) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div style={{ display: "flex", justifyContent: "space-between", marginTop: 12 }}>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              Previous
            </button>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              Next
            </button>
          </div>
        </div>

        {selected && (
          <div className="panel">
            <div className="panel-header">
              <div>
                <h2 className="panel-title">{selected.label} — Observed Profile</h2>
                <span style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>
                  Observed Behaviour Only (No Hidden Labels) | Region {selected.region}
                </span>
              </div>
              <button type="button" className="btn btn-outline btn-sm" onClick={() => setSelected(null)}>
                Close
              </button>
            </div>

            <div className="stat-strip" style={{ marginBottom: 16 }}>
              <div className="stat-box">
                <div className="stat-label">Raw Stake</div>
                <div className="stat-value tabular">{selected.raw_stake.toFixed(2)}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Smoothed Trust</div>
                <div className="stat-value tabular">{selected.smoothed_trust.toFixed(4)}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Effective Trust</div>
                <div className="stat-value tabular">{selected.effective_trust.toFixed(4)}</div>
              </div>
              <div className="stat-box">
                <div className="stat-label">Selection Prob</div>
                <div className="stat-value tabular">{(selected.selection_probability * 100).toFixed(4)}%</div>
              </div>
            </div>

            <h3 style={{ fontSize: 14, margin: "0 0 8px 0" }}>Trust History Across Completed Windows</h3>
            {selected.trust_history.length === 0 ? (
              <div className="notice" style={{ marginBottom: 14 }}>
                Run live simulation slots past at least one 1,000-attempt window to inspect window history.
              </div>
            ) : (
              <div style={{ width: "100%", height: 180, marginBottom: 14 }}>
                <ResponsiveContainer>
                  <LineChart data={selected.trust_history}>
                    <CartesianGrid stroke="#E2DACB" strokeDasharray="3 3" />
                    <XAxis dataKey="window" tick={{ fontSize: 11 }} />
                    <YAxis domain={[0, 1]} tick={{ fontSize: 11 }} width={36} />
                    <Tooltip />
                    <Line type="monotone" dataKey="effective_trust" name="Effective Trust" stroke="#202B38" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="p_bad" name="P(unreliable)" stroke="#A33E3B" strokeWidth={1.5} dot={false} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}

            <h3 style={{ fontSize: 14, margin: "0 0 8px 0" }}>Nine Behavioural Factors &amp; Two-Step Bias Evidence</h3>
            {Object.keys(selected.latest_factors).length === 0 ? (
              <div className="notice">Awaiting first closed 1,000-attempt window.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Feature</th>
                      <th>Latest Value</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(selected.latest_factors).map(([k, v]) => (
                      <tr key={k}>
                        <td className="mono">{k}</td>
                        <td className="tabular">{v}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
