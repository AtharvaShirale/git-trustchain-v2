import { useState } from "react";
import type { FormEvent } from "react";
import { errorText, request, useApi } from "../api/client";
import type { Account, Config, History, Receipt } from "../api/client";
import { AccountSelect, Examples, HistoryTable, LoadState, Pager, Table } from "../components/BankingShared";

import { AdminDrawer } from "../components/TransactionDrawer";

interface Doubt { account: number; validator: number; yes: number; decided: number; disputed_yes: number; disputed_decided: number; excess_approval_score: number; overdraft_approvals: number }

export default function AdminPage() {
  const [tab, setTab] = useState<"history" | "doubt">("history");
  const [offset, setOffset] = useState(0);
  const [doubtOffset, setDoubtOffset] = useState(0);
  const [id, setId] = useState<number>();
  const [comparison, setComparison] = useState<Receipt>();
  const [sender, setSender] = useState("");
  const [receiver, setReceiver] = useState("");
  const [amount, setAmount] = useState("");
  const [seed, setSeed] = useState("");
  const [valid, setValid] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const accounts = useApi<{ accounts: Account[] }>("/user/accounts");
  const config = useApi<Config>("/config");
  const history = useApi<{ chain: History[]; total: number }>(tab === "history" ? "/admin/history?limit=20&offset=" + offset : null);
  const doubt = useApi<{ pairs: Doubt[]; count: number; round: number; threshold: number }>(tab === "doubt" ? "/admin/doubt?limit=25&offset=" + doubtOffset : null);

  async function compare(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await request<Receipt>("/admin/compare", {
        sender: Number(sender), receiver: Number(receiver), amount: Number(amount),
        ...(seed.trim() && { seed: Number(seed) }), proposal_valid: valid,
      });
      setComparison(result);
      setId(result.tx_id);
      setOffset(0);
      setDoubtOffset(0);
      history.reload();
      doubt.reload();
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  return <div className="container bank-page">
    <h1 className="section-heading">Admin</h1>
    <section className="panel bank-panel" id="comparison"><h2>Transaction comparison</h2>
      <LoadState error={accounts.error || config.error} pending={!accounts.data || !config.data} retry={() => { accounts.reload(); config.reload(); }} />
      {accounts.data && config.data && <form className="bank-form admin-form" onSubmit={compare}>
        <AccountSelect id="sender" label="Sender" value={sender} change={value => { setSender(value); if (value === receiver) setReceiver(""); }} accounts={accounts.data.accounts} />
        <AccountSelect id="receiver" label="Receiver" value={receiver} change={setReceiver} accounts={accounts.data.accounts.filter(item => String(item.id) !== sender)} />
        <label>Amount<input required type="number" step="any" min={config.data.min_amount} max={config.data.max_amount} value={amount} onChange={event => setAmount(event.target.value)} /></label>
        <label>Seed (optional)<input type="number" step="1" value={seed} onChange={event => setSeed(event.target.value)} /></label>
        <label className="bank-checkbox"><input type="checkbox" checked={valid} onChange={event => setValid(event.target.checked)} /> Valid proposal</label>
        <button className="btn btn-primary" disabled={busy}>{busy ? "Processing…" : "Run comparison"}</button>
      </form>}
      {error && <p role="alert" className="bank-error">{error}</p>}
    </section>
    <section className="panel bank-panel">
      <div className="bank-switch" aria-label="Admin views">
        <button className="btn btn-outline btn-sm" aria-pressed={tab === "history"} onClick={() => setTab("history")}>Transaction history</button>
        <button className="btn btn-outline btn-sm" aria-pressed={tab === "doubt"} onClick={() => setTab("doubt")}>Doubt List</button>
      </div>
      {tab === "history" ? <>
        <LoadState error={history.error} pending={!history.data} retry={history.reload} />
        {history.data && <><HistoryTable rows={history.data.chain} inspect={transaction => { setComparison(undefined); setId(transaction); }} admin />
          <Pager offset={offset} size={20} total={history.data.total} move={setOffset} /></>}
      </> : <>
        <LoadState error={doubt.error} pending={!doubt.data} retry={doubt.reload} />
        {doubt.data && <><p>Round {doubt.data.round.toLocaleString()} · Excess approval above {doubt.data.threshold} or a recorded overdraft approval.</p>
          {doubt.data.count ? <Table label="Doubt List" headers={["Account", "Validator", "Approvals", "Disputed approvals", "Excess approval", "Overdraft approvals"]}>
            {doubt.data.pairs.map(pair => <tr key={pair.account + "-" + pair.validator}>
              <td>{pair.account}</td><td>{pair.validator}</td><td>{pair.yes} / {pair.decided}</td><td>{pair.disputed_yes} / {pair.disputed_decided}</td>
              <td>{pair.excess_approval_score.toFixed(2)}</td><td>{pair.overdraft_approvals}</td></tr>)}
          </Table> : <p>No flagged pairs.</p>}
          <Pager offset={doubtOffset} size={25} total={doubt.data.count} move={setDoubtOffset} /></>}
      </>}
    </section>
    <Examples />
    {id !== undefined && <AdminDrawer key={id} id={id} initial={comparison} close={() => setId(undefined)} />}
  </div>;
}
