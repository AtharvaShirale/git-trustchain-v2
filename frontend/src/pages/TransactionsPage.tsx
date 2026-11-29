import React, { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { SystemSide, TransactionRow } from "../types";

export const TransactionsPage: React.FC = () => {
  const [system, setSystem] = useState<SystemSide>("trustchain");
  const [statusFilter, setStatusFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<TransactionRow[]>([]);
  const [total, setTotal] = useState(0);
  const [ledgerSummary, setLedgerSummary] = useState<Record<string, number | boolean>>({});
  const [selected, setSelected] = useState<(TransactionRow & {
    sender_current_balance: number;
    sender_current_nonce: number;
    receiver_current_balance: number;
  }) | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadTxs = useCallback(async () => {
    setError(null);
    try {
      const res = await api.transactions({
        system,
        status: statusFilter,
        search,
        page,
        page_size: 25,
      });
      setRows(res.items);
      setTotal(res.total);
      setLedgerSummary(res.ledger_summary);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load transactions");
    }
  }, [system, statusFilter, search, page]);

  useEffect(() => {
    void loadTxs();
  }, [loadTxs]);

  const inspectTx = async (txId: number) => {
    try {
      const d = await api.transactionDetail(txId, system);
      setSelected(d);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load transaction detail");
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / 25));

  const badgeClass = (st: string) => {
    if (st === "committed") return "badge-accept";
    if (st === "rejected" || st === "expired") return "badge-reject";
    if (st === "undecided" || st === "waiting") return "badge-pending";
    return "badge-neutral";
  };

  return (
    <div className="container">
      <h1 className="section-heading">Transactions &amp; Ledger Explorer</h1>
      <p className="section-sub">
        Track transaction lifecycle states from external request admission through mempool waiting,
        slot inclusion, consensus outcome, and deterministic ledger commit. All balances use
        simulated monetary units.
      </p>

      <div className="stat-strip" style={{ marginBottom: 16 }}>
        <div className="stat-box">
          <div className="stat-label">Modelled Day</div>
          <div className="stat-value tabular">{String(ledgerSummary.current_day ?? 0)}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Committed Txs</div>
          <div className="stat-value tabular">{Number(ledgerSummary.committed_count ?? 0).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Rejected Txs</div>
          <div className="stat-value tabular">{Number(ledgerSummary.rejected_count ?? 0).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Expired Txs</div>
          <div className="stat-value tabular">{Number(ledgerSummary.expired_count ?? 0).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Mempool Pending</div>
          <div className="stat-value tabular">{Number(ledgerSummary.mempool_size ?? 0).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Fees Collected</div>
          <div className="stat-value tabular">{Number(ledgerSummary.fees_collected ?? 0).toLocaleString()} units</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Accounting Integrity</div>
          <div className="stat-value">
            <span className={`badge ${ledgerSummary.conservation_ok ? "badge-accept" : "badge-neutral"}`}>
              {ledgerSummary.conservation_ok ? "Conserved" : "Pending"}
            </span>
          </div>
        </div>
      </div>

      <div className="panel" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <select
              className="select-light"
              aria-label="System selector"
              value={system}
              onChange={(e) => {
                setSystem(e.target.value as SystemSide);
                setPage(1);
                setSelected(null);
              }}
            >
              <option value="trustchain">TrustChain Ledger</option>
              <option value="traditional">Traditional PoS Ledger</option>
            </select>

            <select
              className="select-light"
              aria-label="Status filter"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="all">All Lifecycle States</option>
              <option value="committed">Committed</option>
              <option value="waiting">Waiting</option>
              <option value="undecided">Undecided</option>
              <option value="rejected">Rejected</option>
              <option value="expired">Expired</option>
            </select>

            <input
              type="text"
              className="input-light"
              style={{ minWidth: 245 }}
              placeholder="Search Tx ID or Account (e.g. 007)"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
            />
          </div>

          <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadTxs()}>
            Refresh
          </button>
        </div>
      </div>

      {error && <div className="notice notice-error" style={{ marginBottom: 14 }}>{error}</div>}

      <div className={selected ? "grid-2" : ""}>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Transactions ({total.toLocaleString()} recorded)</h2>
            <span className="tabular" style={{ fontSize: 12.5, color: "var(--ink-dark-muted)" }}>
              Page {page} of {totalPages}
            </span>
          </div>

          {rows.length === 0 ? (
            <div className="notice">
              No transactions match this filter yet. Run or step the live simulation to generate traffic.
            </div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Tx ID</th>
                    <th>Accounts</th>
                    <th>Amount (Fee)</th>
                    <th>Nonce</th>
                    <th>Attempts</th>
                    <th>Status</th>
                    <th>Check Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((tx) => (
                    <tr key={tx.tx_id} className="clickable" onClick={() => void inspectTx(tx.tx_id)}>
                      <td className="mono">#{tx.tx_id}</td>
                      <td className="mono">
                        {String(tx.sender).padStart(3, "0")} -&gt; {String(tx.receiver).padStart(3, "0")}
                      </td>
                      <td className="tabular">
                        {tx.amount.toFixed(2)} ({tx.fee.toFixed(0)})
                      </td>
                      <td className="tabular">{tx.nonce}</td>
                      <td className="tabular">{tx.attempt_count}</td>
                      <td>
                        <span className={`badge ${badgeClass(tx.status)}`}>{tx.status}</span>
                      </td>
                      <td className="mono" style={{ fontSize: 11.5 }}>{tx.failure_reason}</td>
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
              <h2 className="panel-title">Transaction #{selected.tx_id} Detail</h2>
              <button type="button" className="btn btn-outline btn-sm" onClick={() => setSelected(null)}>
                Close
              </button>
            </div>
            <div className="table-wrap">
              <table className="data-table">
                <tbody>
                  <tr><td>Sender</td><td className="mono">Account {String(selected.sender).padStart(3, "0")}</td></tr>
                  <tr><td>Receiver</td><td className="mono">Account {String(selected.receiver).padStart(3, "0")}</td></tr>
                  <tr><td>Amount</td><td className="tabular">{selected.amount.toFixed(2)} simulated units</td></tr>
                  <tr><td>Fee</td><td className="tabular">{selected.fee.toFixed(2)} simulated units</td></tr>
                  <tr><td>Tx Nonce</td><td className="tabular">{selected.nonce}</td></tr>
                  <tr><td>Arrival Time</td><td className="tabular">{selected.arrival_ms.toFixed(1)} ms</td></tr>
                  <tr><td>First Included Slot</td><td className="tabular">{selected.first_included_slot ?? "Not yet included"}</td></tr>
                  <tr><td>Consensus Outcome</td><td className="tabular">{selected.consensus_outcome === 1 ? "Accepted (1)" : selected.consensus_outcome === 0 ? "Rejected (0)" : "Undecided / Waiting"}</td></tr>
                  <tr><td>Ledger Committed</td><td className="tabular">{selected.committed ? `Yes (at ${selected.commit_ms?.toFixed(1)} ms)` : "No"}</td></tr>
                  <tr><td>Validation Result</td><td className="mono">{selected.failure_reason}</td></tr>
                  <tr><td>Sender Current Balance</td><td className="tabular">{selected.sender_current_balance.toLocaleString()} units (nonce {selected.sender_current_nonce})</td></tr>
                  <tr><td>Receiver Current Balance</td><td className="tabular">{selected.receiver_current_balance.toLocaleString()} units</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
