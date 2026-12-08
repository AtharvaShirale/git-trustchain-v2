import React, { useCallback, useEffect, useRef, useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, CartesianGrid } from "recharts";
import { api } from "../api/client";
import type { SystemSide, ValidatorDetail, ValidatorRow } from "../types";

const formatProbability = (value: number) => value > 0 && value < .000005 ? "<0.0005%" : `${(value * 100).toFixed(3)}%`;

const factorLabels: Record<string, string> = {
  uptime: "On-time participation", latency_rel_mean: "Mean relative response time",
  latency_rel_p95: "95th-percentile relative response time", approve_rate: "Approval rate",
  agree_accept: "Agreement on acceptance", agree_reject: "Agreement on rejection",
  disagree_rate: "Disagreement rate", bias_score_max: "Highest combined bias score",
  bias_n_flagged: "Flagged accounts", peer_bias_max: "Highest peer-relative bias score",
  hist_bias_max: "Highest historical bias score",
};

export const ValidatorsPage: React.FC<{ sessionGeneration?: string }> = ({ sessionGeneration }) => {
  const [system, setSystem] = useState<SystemSide>("trustchain");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => { setQuery(search.trim()); setPage(1); }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  const [region, setRegion] = useState("all");
  const [sortBy, setSortBy] = useState("proposer_weight");
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<ValidatorRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ValidatorDetail | null>(null);

  const listRequest = useRef(0);
  const detailRequest = useRef(0);
  const [observationWindow, setObservationWindow] = useState<number | null>(null);
  const [trustVersion, setTrustVersion] = useState<number | null>(null);
  const closeDetail = () => { detailRequest.current++; setSelected(null); };

  const loadList = useCallback(async () => {
    const request = ++listRequest.current;
    setLoading(true);
    setError(null);
    try {
      const res = await api.validators({
        system,
        search: query,
        region,
        sort_by: sortBy,
        descending: true,
        page,
        page_size: 25,
      });
      if (request !== listRequest.current) return;
      setRows(res.items);
      setObservationWindow(res.observation_window ?? null);
      setTrustVersion(res.trust_version ?? null);
      setTotal(res.total);
    } catch (err) {
      if (request === listRequest.current) setError(err instanceof Error ? err.message : "Failed to load validators");
    } finally {
      if (request === listRequest.current) setLoading(false);
    }
  }, [system, query, region, sortBy, page]);

  useEffect(() => {
    void loadList();
    return () => { listRequest.current++; detailRequest.current++; };
  }, [loadList, sessionGeneration]);

  useEffect(() => {
    if (!selected) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") { detailRequest.current++; setSelected(null); }
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [selected]);

  const inspectRow = async (vid: number) => {
    const request = ++detailRequest.current;
    setSelected(null);
    try {
      const d = await api.validatorDetail(vid, system);
      if (request === detailRequest.current) setSelected(d);
    } catch (err) {
      if (request === detailRequest.current) setError(err instanceof Error ? err.message : "Failed to load validator details");
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / 25));

  return (
    <div className="container">
      <h1 className="section-heading">Validator Explorer</h1>
      <p className="section-sub">
        Compare validator stake, observed participation and the chance of proposing the next block.
      </p>

      <div className="panel" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
            <select
              className="select-light"
              aria-label="System selector"
              value={system}
              onChange={(e) => {
                closeDetail();
                listRequest.current++;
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
              aria-label="Search validator ID"
              placeholder="Search validator ID"
              value={search}
              onChange={(e) => {
                closeDetail();
                setSearch(e.target.value);
              }}
            />

            <select
              className="select-light"
              aria-label="Region filter"
              value={region}
              onChange={(e) => {
                closeDetail();
                listRequest.current++;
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
              onChange={(e) => { closeDetail(); listRequest.current++; setSortBy(e.target.value); setPage(1); }}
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

      <p className="observation-context" aria-live="polite">{loading ? "Loading the selected policy…" : observationWindow == null
        ? "No completed observation window for this policy yet."
        : `Latest completed window ${observationWindow.toLocaleString()}${system === "trustchain" && trustVersion !== null ? ` · Trust version ${trustVersion}` : ""}`}
        {system === "trustchain" && " A prior is used before scored history is available, including warm-up and cold start."}
      </p>
      <div>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">{error ? "Validators unavailable" : loading ? "Loading validators…" : `Validators (${total} matching)`}</h2>
            <span className="tabular" style={{ fontSize: 12.5, color: "var(--ink-dark-muted)" }}>
              Page {page} of {totalPages}
            </span>
          </div>

          {error ? <p role="status">Validator data is unavailable.</p> : loading && rows.length === 0 ? (
            <div className="notice" role="status">Loading validators…</div>
          ) : rows.length === 0 ? (
            <div className="notice">No validators match these filters.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>ID</th>
                    <th className="validator-secondary">Region</th>
                    <th>Raw Stake</th>
                    <th className="validator-secondary">Predicted unreliability</th>
                    <th>Effective Trust</th>
                    <th className="validator-secondary">Proposer weight</th>
                    <th>Selection chance</th>
                    <th>On-time participation</th>
                    <th className="validator-secondary">Bias score</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr
                      key={r.validator_id}
                    >
                      <td><button className="text-button mono" type="button" onClick={() => void inspectRow(r.validator_id)}>{r.label}</button></td>
                      <td className="tabular validator-secondary">R{r.region}</td>
                      <td className="tabular">{r.raw_stake.toLocaleString(undefined, { maximumFractionDigits: 1 })}</td>
                      <td className="tabular validator-secondary">
                        {r.p_bad !== null ? r.p_bad.toFixed(3) : "—"}
                        {r.is_prior && system === "trustchain" ? " (prior)" : ""}
                      </td>
                      <td className="tabular">{system === "traditional" ? "—" : `${r.effective_trust.toFixed(4)}${r.is_prior ? " (prior)" : ""}`}</td>
                      <td className="tabular validator-secondary">{r.proposer_weight.toLocaleString(undefined, { maximumFractionDigits: 1 })}</td>
                      <td className="tabular">{formatProbability(r.selection_probability)}</td>
                      <td className="tabular">{r.observed_uptime !== null ? r.observed_uptime.toFixed(3) : "—"}</td>
                      <td className="tabular validator-secondary">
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

        {selected && selected.system === system && (
          <div className="drawer-backdrop" onClick={closeDetail}>
          <div className="drawer-panel" role="dialog" aria-modal="true" aria-label={selected.label} onClick={(event) => event.stopPropagation()}>
            <div className="panel-header">
              <div>
                <h2 className="panel-title">{selected.label} — Observed Profile</h2>
                <span style={{ fontSize: 12, color: "var(--ink-dark-muted)" }}>
                  {selected.system === "traditional" ? "Traditional PoS" : "TrustChain"} · Region {selected.region} · {selected.observation_window == null ? "No completed window" : `Window ${selected.observation_window}`}
                </span>
              </div>
              <button type="button" className="btn btn-outline btn-sm" onClick={closeDetail} autoFocus>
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
                {selected.system === "traditional" ? "Traditional PoS uses raw stake for proposer selection and has no trust-score history." : "Trust history is available after the first observation window closes."}
              </div>
            ) : (
              <div style={{ width: "100%", height: 180, marginBottom: 14 }}>
                <ResponsiveContainer>
                  <LineChart data={selected.trust_history}>
                    <CartesianGrid stroke="#E3E7F0" strokeDasharray="3 3" />
                    <XAxis dataKey="window" tick={{ fontSize: 11 }} />
                    <YAxis domain={[0, 1]} tick={{ fontSize: 11 }} width={36} />
                    <Tooltip />
                    <Line type="monotone" dataKey="effective_trust" name="Effective Trust" stroke="#1B4FD8" strokeWidth={2} dot={false} isAnimationActive={false} />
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
                        <td>{factorLabels[k] ?? k.replace(/_/g, " ")}</td>
                        <td className="tabular">{v}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
          </div>
        )}
      </div>
    </div>
  );
};
