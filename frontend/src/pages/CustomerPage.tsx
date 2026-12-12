import { useState } from "react";
import type { FormEvent } from "react";
import { errorText, request, units, useApi } from "../api/client";
import type { Account, Config, History, Receipt } from "../api/client";
import { AccountSelect, HistoryTable, LoadState, Pager, Status } from "../components/BankingShared";

import { CustomerDrawer } from "../components/TransactionDrawer";

export default function CustomerPage() {
  const accounts = useApi<{ accounts: Account[] }>("/user/accounts");
  const config = useApi<Config>("/config");
  const [selected, setSelected] = useState("");
  const [account, setAccount] = useState<number>();
  const [receiver, setReceiver] = useState("");
  const [amount, setAmount] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [transaction, setTransaction] = useState<number>();
  const [receipt, setReceipt] = useState<Receipt>();
  const balance = useApi<Account>(account === undefined ? null : "/user/balance?account_id=" + account);
  const history = useApi<{ total: number; transactions: History[] }>(account === undefined ? null :
    "/user/transactions?limit=20&account_id=" + account + "&offset=" + offset);

  async function open(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const login = await request<{ account_id: number }>("/user/login", { account_id: Number(selected) });
      setAccount(login.account_id);
      setOffset(0);
      setReceipt(undefined);
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setReceipt(undefined);
    try {
      const result = await request<Receipt>("/user/send", { sender: account, receiver: Number(receiver), amount: Number(amount),
      });
      setReceipt(result);
      setOffset(0);
      setAmount("");
      balance.reload();
      history.reload();
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  async function close() {
    setBusy(true);
    setError("");
    try {
      await request("/user/logout", {});
      setAccount(undefined);
      setReceipt(undefined);
      setAmount("");
      setReceiver("");
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  return <div className="container bank-page">
    <h1 className="section-heading">Customer</h1>
    <p className="section-sub">Demo accounts use simulated units.</p>
    <LoadState error={accounts.error} pending={!accounts.data} retry={accounts.reload} />
    {error && <p className="bank-error" role="alert">{error}</p>}
    {accounts.data && account === undefined && <section className="panel bank-panel">
      <form onSubmit={open} className="bank-form">
        <AccountSelect id="account" label="Customer account" value={selected} change={setSelected} accounts={accounts.data.accounts} />
        <button className="btn btn-primary" disabled={busy}>Open account</button>
      </form>
    </section>}
    {accounts.data && account !== undefined && <>
      <div className="bank-columns">
        <section className="panel bank-panel"><h2>Account balance</h2>
          <LoadState error={balance.error} pending={!balance.data} retry={balance.reload} />
          {balance.data && <><p>{balance.data.name} (#{account})</p><strong className="bank-balance">{units(balance.data.balance)}</strong></>}
          <p><button className="btn btn-outline btn-sm" disabled={busy} onClick={() => void close()}>Close account</button></p>
        </section>
        <section className="panel bank-panel"><h2>Send payment</h2>
          <LoadState error={config.error} pending={!config.data} retry={config.reload} />
          {config.data && <><p>Settlement fee {units(config.data.transfer_fee)}</p>
            <form className="bank-form" onSubmit={send}>
              <AccountSelect id="receiver" label="Receiver" value={receiver} change={setReceiver} accounts={accounts.data.accounts.filter(item => item.id !== account)} />
              <label>Amount<input type="number" required step="any" min={config.data.min_amount} max={config.data.max_amount}
                value={amount} onChange={event => setAmount(event.target.value)} /></label>
              <button className="btn btn-primary" disabled={busy}>{busy ? "Processing…" : "Send payment"}</button>
            </form></>}
          {receipt && <div className="bank-receipt" role="status"><strong>Payment #{receipt.tx_id}</strong>{" "}
            <Status text={receipt.settled ? "Settled" : "Not settled"} good={receipt.settled} />
            <p>{units(receipt.amount)} to {receipt.receiver_name}. Balance after processing {units(receipt.sender_balance)}.</p>
          </div>}
        </section>
      </div>
      <section className="panel bank-panel"><h2>Payment history</h2>
        <LoadState error={history.error} pending={!history.data} retry={history.reload} />
        {history.data && <><HistoryTable rows={history.data.transactions} inspect={setTransaction} />
          <Pager offset={offset} size={20} total={history.data.total} move={setOffset} /></>}
      </section>
      {transaction !== undefined && <CustomerDrawer key={transaction} id={transaction} account={account} close={() => setTransaction(undefined)} />}
    </>}
  </div>;
}
