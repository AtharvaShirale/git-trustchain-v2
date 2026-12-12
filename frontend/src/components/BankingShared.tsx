import type { ReactNode } from "react";
import { units, useApi } from "../api/client";
import type { Account, History, Transfer } from "../api/client";

export function Status({ text, good }: { text: ReactNode; good: boolean }) {
  return <span className={"bank-badge " + (good ? "is-good" : "is-bad")}>{text}</span>;
}

export function LoadState({ error, pending, retry }: { error?: string; pending: boolean; retry?: () => void }) {
  if (error) return <div className="bank-error"><p role="alert">{error}</p>
    {retry && <button className="btn btn-outline btn-sm" onClick={retry}>Retry</button>}</div>;
  return pending ? <p role="status">Loading…</p> : null;
}

export function Table({ headers, children, label }: { headers: string[]; children: ReactNode; label: string }) {
  return <div className="bank-table" tabIndex={0} role="region" aria-label={label}><table>
    <thead><tr>{headers.map(header => <th scope="col" key={header}>{header}</th>)}</tr></thead>
    <tbody>{children}</tbody>
  </table></div>;
}

export function Pager({ offset, total, size, move }: { offset: number; total: number; size: number; move: (offset: number) => void }) {
  if (!total) return null;
  return <div className="bank-pager">
    <button className="btn btn-outline btn-sm" disabled={!offset} onClick={() => move(Math.max(0, offset - size))}>Previous</button>
    <span>{offset + 1}–{Math.min(offset + size, total)} of {total.toLocaleString()}</span>
    <button className="btn btn-outline btn-sm" disabled={offset + size >= total} onClick={() => move(offset + size)}>Next</button>
  </div>;
}

export function AccountSelect({ id, label, value, change, accounts }: {
  id: string; label: string; value: string; change: (value: string) => void; accounts: Account[];
}) {
  return <label htmlFor={id}>{label}<select id={id} required value={value} onChange={event => change(event.target.value)}>
    <option value="">Select account</option>
    {accounts.map(account => <option key={account.id} value={account.id}>{account.name} (#{account.id})</option>)}
  </select></label>;
}

export function HistoryTable({ rows, inspect, admin = false }: { rows: History[]; inspect: (id: number) => void; admin?: boolean }) {
  if (!rows.length) return <p>No payments yet.</p>;
  const headers = ["ID", "Sender \u2192 receiver", "Amount", ...(admin ? ["Traditional PoS", "TrustChain"] : []), "Settlement"];
  return <Table headers={headers} label="Transaction history">
    {rows.map(row => <tr key={row.tx_id} className="history-row" onClick={event => {
      event.currentTarget.querySelector("button")?.focus({ preventScroll: true });
      inspect(row.tx_id);
    }}>
      <td><button type="button" className="bank-link" aria-label={"Transaction #" + row.tx_id} onClick={event => {
        event.stopPropagation();
        inspect(row.tx_id);
      }}>#{row.tx_id}</button></td>
      <td>{row.sender_name} &rarr; {row.receiver_name}</td><td>{units(row.amount)}</td>
      {admin && <>
        <td><Status text={row.traditional_outcome} good={row.traditional_outcome === "accepted"} /></td>
        <td><Status text={row.trustchain_outcome} good={row.trustchain_outcome === "accepted"} /></td>
      </>}
      <td><Status text={row.settled ? "Settled" : "Not settled"} good={row.settled} /></td>
    </tr>)}
  </Table>;
}

interface Example extends Transfer { traditional_outcome: string; trustchain_outcome: string }

export function Examples() {
  const examples = useApi<{ examples: Example[] }>("/examples");
  return <section className="panel bank-panel" aria-labelledby="example-title">
    <h2 id="example-title">Transaction examples</h2>
    <p>Illustrative payments</p>
    <LoadState error={examples.error} pending={!examples.data} retry={examples.reload} />
    {examples.data && <div className="example-grid">{examples.data.examples.map(example =>
      <article className="example" key={example.tx_id}>
        <div className="example-heading"><h3>SAMPLE#{example.tx_id}</h3><strong>{units(example.amount)}</strong></div>
        <p className="example-parties"><span>{example.sender_name} (#{example.sender})</span><span aria-hidden="true">&rarr;</span><span>{example.receiver_name} (#{example.receiver})</span></p>
        <dl><div><dt>Traditional PoS</dt><dd><Status text={example.traditional_outcome} good={example.traditional_outcome === "accepted"} /></dd></div>
          <div><dt>TrustChain</dt><dd><Status text={example.trustchain_outcome} good={example.trustchain_outcome === "accepted"} /></dd></div>
          <div><dt>Settlement</dt><dd><Status text={example.trustchain_outcome === "accepted" ? "Settled" : "Not settled"} good={example.trustchain_outcome === "accepted"} /></dd></div>
        </dl>
      </article>
    )}</div>}
  </section>;
}
