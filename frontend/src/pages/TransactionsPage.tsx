import { DetailSection } from "../components/DetailSection";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { SystemSide, TransactionRow } from "../types";
import { PaymentLab } from "../components/PaymentLab";

export const TransactionsPage: React.FC<{ sessionGeneration?: string; protectedNetwork?: boolean }> = ({ sessionGeneration, protectedNetwork }) => {
  const [system, setSystem] = useState<SystemSide>("trustchain");
  const [statusFilter, setStatusFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => { setQuery(search.trim()); setPage(1); }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);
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
  const refreshId = useRef(0);
  const detailId = useRef(0);
  const [loading, setLoading] = useState(false);
  const invalidateSelection = () => { detailId.current++; setSelected(null); };

  const loadTxs = useCallback(async () => {
    if (!historyOpen) return;
    const requestId = ++refreshId.current;
    setError(null);
    setLoading(true);
    try {
      const res = await api.transactions({
        system,
        status: statusFilter,
        search: query,
        page,
        page_size: 25,
      });
      if (requestId !== refreshId.current) return;
      setRows(res.items);
      setTotal(res.total);
      setLedgerSummary(res.ledger_summary);
    } catch (err) {
      if (requestId !== refreshId.current) return;
      setError(err instanceof Error ? err.message : "Failed to load transactions");
    } finally {
      if (requestId === refreshId.current) setLoading(false);
    }
  }, [system, statusFilter, query, page, historyOpen]);

  useEffect(() => {
    void loadTxs();
    return () => { refreshId.current += 1; detailId.current += 1; };
  }, [loadTxs, sessionGeneration]);

  useEffect(() => { setSelected(null); }, [sessionGeneration]);

  const inspectTx = async (txId: number) => {
    const request = ++detailId.current;
    setSelected(null);
    try {
      const d = await api.transactionDetail(txId, system);
      if (request === detailId.current) setSelected(d);
    } catch (err) {
      if (request === detailId.current) setError(err instanceof Error ? err.message : "Failed to load transaction detail");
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
      <h1 className="section-heading">Transactions</h1>
      <p className="section-sub">
        Make a simulated payment and compare how both ledgers process it.
      </p>

      <PaymentLab refreshExplorer={loadTxs} sessionGeneration={sessionGeneration} protectedNetwork={protectedNetwork} />
      <DetailSection className="ledger-explorer" onOpenChange={setHistoryOpen} title={<>Transaction History</>}>

      <div className="stat-strip" style={{ marginBottom: 16 }}>
        <div className="stat-box">
          <div className="stat-label">Modelled day</div>
          <div className="stat-value tabular">{ledgerSummary.current_day == null ? "—" : String(ledgerSummary.current_day)}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Committed Txs</div>
          <div className="stat-value tabular">{ledgerSummary.committed_count == null ? "—" : Number(ledgerSummary.committed_count).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Rejected Txs</div>
          <div className="stat-value tabular">{ledgerSummary.rejected_count == null ? "—" : Number(ledgerSummary.rejected_count).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Expired Txs</div>
          <div className="stat-value tabular">{ledgerSummary.expired_count == null ? "—" : Number(ledgerSummary.expired_count).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Mempool Pending</div>
          <div className="stat-value tabular">{ledgerSummary.mempool_size == null ? "—" : Number(ledgerSummary.mempool_size).toLocaleString()}</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Fees Collected</div>
          <div className="stat-value tabular">{ledgerSummary.fees_collected == null ? "—" : Number(ledgerSummary.fees_collected).toLocaleString()} units</div>
        </div>
        <div className="stat-box">
          <div className="stat-label">Accounting Integrity</div>
          <div className="stat-value">
            <span className={`badge ${ledgerSummary.conservation_ok == null ? "badge-neutral" : ledgerSummary.conservation_ok ? "badge-accept" : "badge-reject"}`}>
              {ledgerSummary.conservation_ok == null ? "Pending" : ledgerSummary.conservation_ok ? "Conserved" : "Mismatch"}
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
                invalidateSelection();
                refreshId.current++;
                setSystem(e.target.value as SystemSide);
                setPage(1);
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
                invalidateSelection();
                refreshId.current++;
                setStatusFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="all">All Lifecycle States</option>
              <option value="committed">Committed</option>
              <option value="accepted">Accepted without commit</option>
              <option value="waiting">Waiting</option>
              <option value="undecided">Undecided</option>
              <option value="rejected">Rejected</option>
              <option value="expired">Expired</option>
            </select>

            <input
              type="text"
              className="input-light"
              style={{ width: "min(100%, 270px)" }}
              aria-label="Search by transaction or account" placeholder="Transaction or account ID"
              value={search}
              onChange={(e) => {
                invalidateSelection();
                setSearch(e.target.value);
              }}
            />
          </div>

          <button type="button" className="btn btn-outline btn-sm" onClick={() => void loadTxs()}>
            Refresh
          </button>
        </div>
      </div>

      {error && <div role="alert" className="notice notice-error" style={{ marginBottom: 14 }}>{error}</div>}

      <div className={selected ? "grid-2" : ""}>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Transactions ({total.toLocaleString()} recorded)</h2>
            <span className="tabular" style={{ fontSize: 12.5, color: "var(--ink-dark-muted)" }}>
              Page {page} of {totalPages}
            </span>
          </div>

          {error ? <p role="status">Transaction history is unavailable.</p> : loading && rows.length === 0 ? <p className="notice" role="status">Loading ledger entries…</p> : rows.length === 0 ? (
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
                    <tr key={tx.tx_id}>
                      <td className="mono"><button type="button" className="btn btn-outline btn-sm" onClick={() => void inspectTx(tx.tx_id)}>#{tx.tx_id}</button></td>
                      <td className="mono">
                        {String(tx.sender).padStart(3, "0")} -&gt; {String(tx.receiver).padStart(3, "0")}
                      </td>
                      <td className="tabular">
                        {tx.amount.toFixed(2)} ({tx.fee.toFixed(2)})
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
              <button type="button" className="btn btn-outline btn-sm" onClick={invalidateSelection}>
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
      </DetailSection>
    </div>
  );
};
