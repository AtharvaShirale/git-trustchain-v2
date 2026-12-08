import { DetailSection } from "../components/DetailSection";
import { useCallback, useEffect, useRef, useState } from "react";
import { claimLiveSession, clearOwnerSession, hasOwnerSession, HttpRequestError, recoverBanking, requestJson } from "../api/client";
import type { LabAccount, PaymentReceipt, SystemSide } from "../types";

const policies = ["traditional", "trustchain"] as const;
const labels = { traditional: "Traditional PoS", trustchain: "TrustChain" };
const accountNumber = (id: number) => String(id).padStart(3, "0");
const money = (minor: number) => (minor / 100).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const statusText = (status: string) => status === "accepted" ? "Accepted, settlement failed" :
  status === "waiting" || status === "included" || status === "undecided" ? "Pending" :
  status.charAt(0).toUpperCase() + status.slice(1);
const failureText: Record<string, string> = {
  insufficient_balance: "The sender balance could not cover the amount and fee.",
  daily_limit_exceeded: "The sender reached the daily spending limit.",
  nonce_mismatch: "The sender nonce did not match the ledger.",
  sender_inactive: "The sender account was inactive.",
  receiver_inactive: "The receiver account was inactive.",
};
const customerKey = "trustchain-customer";
const submissionKey = "trustchain-customer-request";
const expired = "Customer access ended. Ask the administrator for a current code.";
function readPending(): { input: string; key: string } | null {
  try {
    const item = JSON.parse(sessionStorage.getItem(submissionKey) ?? "null");
    return typeof item?.input === "string" && typeof item?.key === "string" ? item : null;
  } catch {
    return null;
  }
}
const auth = (code: string) => ({ Authorization: `Bearer ${code}` });
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

type Account = LabAccount & { name: string; session_id: string; fee_minor: number; accepting_payments: boolean; network_busy: boolean; pending_payment: boolean; account_ids: number[]; scheduled_pending: Record<SystemSide, number>; next_payment_before?: number | null };
type Receipt = { id: number; sender: number; receiver: number; amount_minor: number; fee_minor: number; sides: Record<SystemSide, {
  status: string; resolved: boolean; attempt_count: number; finality_ms: number | null;
  sender_debit_minor: number | null; receiver_credit_minor: number | null; expiration_reason: string | null; failure_reason: string | null;
}> };
type Profile = { account_id: number; name: string; revoked?: boolean };
type ManualAccounts = {
  session_id: string; mode: string | null; fee_minor: number; original_count: number;
  accounts: Array<{ account_id: number; balances: LabAccount["balances"] }>;
};

export function BankingPage({ hosted, onAdmin, openResearch }: { hosted: boolean; onAdmin: () => void; openResearch: () => void }) {
  const [tab, setTab] = useState<"customer" | "admin">("customer");
  return <div className="container bank-page">
    <h1 className="section-heading">Banking Portal</h1>
    <p className="section-sub">{hosted ? "Restricted hosted demonstration." : "Local demonstration."} Account and payment history are saved. All balances use simulated units.</p>
    <div className="control-group" aria-label="Access type">
      {(["customer", "admin"] as const).map((kind) => <button type="button" key={kind}
        className={`btn ${kind === tab ? "btn-primary" : "btn-outline"}`} aria-pressed={kind === tab} onClick={() => setTab(kind)}>
        {kind === "admin" ? "Administrator" : "Customer"}
      </button>)}
    </div>
    {tab === "customer" && <CustomerPortal />}
    {tab === "admin" && <Administrator hosted={hosted} onAdmin={onAdmin} openResearch={openResearch} />}
  </div>;
}

function CodeForm({ label, login, customer = false }: { label: string; login: (code: string, account: number, progress: (value: string) => void, signal: AbortSignal) => Promise<void>; customer?: boolean }) {
  const [account, setAccount] = useState("");
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const action = useRef<AbortController | null>(null);
  useEffect(() => () => action.current?.abort(), []);
  return <form className="control-group bank-form" onSubmit={async (event) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    const controller = new AbortController();
    action.current = controller;
    try {
      await login(value.trim(), Number(account), setProgress, controller.signal);
      setValue("");
    } catch (err) {
      if (!controller.signal.aborted) setError(message(err));
    } finally {
      setBusy(false);
      setProgress("");
    }
  }}>
    {customer && <label>Account number<input className="input-light" autoComplete="username" inputMode="numeric" pattern="[0-9]{1,6}" required value={account} onChange={(event) => setAccount(event.target.value)} /></label>}
    <label>{label}<input type="password" autoComplete="current-password" className="input-light" required value={value} onChange={(event) => setValue(event.target.value)} /></label>
    <button className="btn btn-primary" disabled={busy}>Sign in</button>
    {progress && <p role="status">{progress}</p>}
    {error && <p role="alert">{error}</p>}
  </form>;
}

function CustomerPortal() {
  const [code, setCode] = useState(() => sessionStorage.getItem(customerKey) ?? "");
  const [account, setAccount] = useState<Account | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [receiver, setReceiver] = useState("");
  const [amount, setAmount] = useState("100.00");
  const [error, setError] = useState("");
  const [accessNotice, setAccessNotice] = useState("");
  const [historyBefore, setHistoryBefore] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ input: string; key: string } | null>(null);
  const inFlight = useRef(false);
  const pollingEpoch = useRef(0);

  function clearCustomer() {
    sessionStorage.removeItem(customerKey);
    setAccount(null); setCode(""); setError(""); setPicked(null); setReceipt(null);
    setHistoryBefore(null);
    pending.current = null;
  }

  useEffect(() => {
    if (!code) return;
    let live = true;
    let timer: number;
    const read = async () => {
      if (inFlight.current) { timer = window.setTimeout(read, 1200); return; }
      const revision = pollingEpoch.current;
      try {
        const [details, selected] = await Promise.all([
          requestJson<Account>(`/api/bank/account${historyBefore == null ? "" : `?before=${historyBefore}`}`, { headers: auth(code) }),
          picked == null ? null : requestJson<Receipt>(`/api/bank/payments/${picked}`, { headers: auth(code) }),
        ]);
        if (live && revision === pollingEpoch.current && !inFlight.current) { setAccount(details); setReceipt(selected); }
      } catch (err) {
        if (live && revision === pollingEpoch.current) {
          if (err instanceof HttpRequestError && err.status === 401) {
            clearCustomer(); setAccessNotice(expired);
            return;
          }
          setError(message(err));
        }
      }
      if (live) timer = window.setTimeout(read, 1200);
    };
    void read();
    return () => { live = false; window.clearTimeout(timer); };
  }, [code, picked, historyBefore]);

  const validAmount = /^\d+(?:\.\d{1,2})?$/.test(amount);
  const [whole, fraction = ""] = amount.split(".");
  const minor = validAmount ? Number(whole) * 100 + Number(fraction.padEnd(2, "0")) : 0;
  const amountInRange = minor >= 10000 && minor <= 2000000;
  const debit = minor + (account?.fee_minor ?? 0);
  const shortLedgers = account && amountInRange
    ? policies.filter((side) => account.balances[side].balance_minor < debit)
    : [];
  const allShort = shortLedgers.length === policies.length;
  const canSend = !allShort && account?.accepting_payments && !account.network_busy && !account.pending_payment
    && receiver !== "" && Number(receiver) !== account.account_id && minor >= 10000 && minor <= 2000000;
  return <section className="panel bank-panel">
    {!code && <>
      <h2>Access your account</h2>
      <p>Use your account number and private access code.</p>
      <CodeForm label="Private access code" customer login={async (value, accountId, progress, signal) => {
        const { token } = await recoverBanking<{token: string}>("/api/bank/login", {
          method: "POST", body: JSON.stringify({ account_id: accountId, code: value }),
        }, progress, signal);
        const details = await requestJson<Account>("/api/bank/account", { headers: auth(token), signal });
        setAccount(details); setCode(token); setAccessNotice(""); sessionStorage.setItem(customerKey, token);
      }} />
    </>}
    {code && <button type="button" className="btn btn-outline bank-signout" disabled={busy} onClick={() => void requestJson("/api/bank/logout", { method: "POST", headers: auth(code) })
      .then(clearCustomer).catch(err => {
        if (err instanceof HttpRequestError && err.status === 401) clearCustomer();
        else setError(message(err));
      })}>Sign out</button>}
    {account && <>
      <h2>{account.name} · Account {accountNumber(account.account_id)}</h2>
      <div className="grid-2 bank-pair">{policies.map((side) => <div className="stat-box" key={side}>
        <div className="stat-label">{labels[side]} balance</div><strong className="stat-value tabular">{money(account.balances[side].balance_minor)} units</strong>
      </div>)}</div>
      <form className="control-group bank-form" onSubmit={async (event) => {
        event.preventDefault();
        if ((!canSend && !pending.current) || inFlight.current) return;
        inFlight.current = true; pollingEpoch.current++; setBusy(true); setError("");
        try {
          const input = JSON.stringify([account.session_id, account.account_id, Number(receiver), minor]);
          const saved = readPending();
          if (pending.current?.input !== input) pending.current = saved?.input === input
            ? saved : { input, key: crypto.randomUUID() };
          sessionStorage.setItem(submissionKey, JSON.stringify(pending.current));
          const result = await requestJson<{ id: number }>("/api/bank/payments", {
            method: "POST", headers: auth(code),
            body: JSON.stringify({ key: pending.current.key, session_id: account.session_id, receiver: Number(receiver), amount_minor: minor }),
          });
          sessionStorage.removeItem(submissionKey);
          pending.current = null; setReceipt(null); setPicked(result.id);
          setAccount((current) => current && ({ ...current, pending_payment: true }));
        } catch (err) {
          if (err instanceof HttpRequestError && err.status === 401) {
            clearCustomer(); setAccessNotice(expired);
          } else {
            setError(message(err));
          }
        } finally { setBusy(false); inFlight.current = false; }
      }}>
        <label>Receiver<select className="select-light" value={receiver} onChange={(event) => { pending.current = null; setReceiver(event.target.value); }} required>
          <option value="">Select an account</option>
          {account.account_ids.filter((id) => id !== account.account_id).map((id) => <option key={id} value={id}>Account {accountNumber(id)}</option>)}
        </select></label>
        <label>Amount<input className="input-light" inputMode="decimal" required value={amount} onChange={(event) => { pending.current = null; setAmount(event.target.value); }} /></label>
        <button className="btn btn-primary" disabled={busy || (!canSend && !pending.current)}>{pending.current && error ? "Retry payment request" : "Send paired payment"}</button>
      </form>
      <p className="payment-hint">Balances above are current. Earlier scheduled requests can still settle and change them. Outstanding scheduled requests · Traditional PoS {account.scheduled_pending.traditional.toLocaleString()} · TrustChain {account.scheduled_pending.trustchain.toLocaleString()}.</p>
      <p>Fee {money(account.fee_minor)} units per committed ledger. {minor >= 10000 && minor <= 2000000 ? `Total debit if committed ${money(minor + account.fee_minor)} units.` : "Enter 100 to 20,000 units."}</p>
      {allShort && <p className="notice notice-error" role="status">Neither ledger currently has enough funds for this payment and fee.</p>}
      {shortLedgers.length === 1 && <p className="notice" role="status">{labels[shortLedgers[0]]} currently has insufficient funds. You can still send the paired payment. Each ledger validates and settles independently.</p>}
      {(account.network_busy || account.pending_payment || !account.accepting_payments) && <p role="status">
        {!account.accepting_payments ? "The administrator must return the session to Individual Mode." : "A payment or network operation is in progress."}
      </p>}
      {picked != null && receipt == null && <p role="status">Loading payment #{picked}…</p>}
      {receipt?.id === picked && receipt && <section aria-label="Paired receipt">
        <h3>Payment #{receipt.id} · {money(receipt.amount_minor)} units</h3>
        <p>Account {accountNumber(receipt.sender)} to account {accountNumber(receipt.receiver)}</p>
        <div className="grid-2 bank-pair">{policies.map((side) => {
          const result = receipt.sides[side];
          return <div key={side} className="stat-box"><strong>{labels[side]}</strong><p>{statusText(result.status)} · {result.attempt_count} voting {result.attempt_count === 1 ? "attempt" : "attempts"}</p>
            {result.failure_reason && <p>{failureText[result.failure_reason] ?? `Validation result · ${result.failure_reason.replace(/_/g, " ")}.`}</p>}
            {result.expiration_reason && <p>{result.expiration_reason === "attempt_limit" ? "The voting attempt limit was reached." : "The payment reached its slot age limit."}</p>}
            {result.resolved && <p>Sender debit {money(result.sender_debit_minor ?? 0)} · Receiver credit {money(result.receiver_credit_minor ?? 0)} units</p>}
            {result.finality_ms != null && <p>Finality {(result.finality_ms / 1000).toFixed(3)} s</p>}</div>;
        })}</div>
      </section>}
      <h3>Your manual payment history</h3>
      {account.payments.length === 0 ? <p>No manual payments yet.</p> : <ul className="bank-history">
        {account.payments.map((payment) => <li key={payment.id}>
          <button className="btn btn-outline btn-sm" aria-label={`Open payment ${payment.id}`} aria-pressed={picked === payment.id}
            onClick={() => { if (picked !== payment.id) { setReceipt(null); setPicked(payment.id); } }}>#{payment.id}</button>
          <span>{payment.sender === account.account_id ? `To ${accountNumber(payment.receiver)}` : `From ${accountNumber(payment.sender)}`} · {money(payment.amount_minor)} units</span>
          {policies.map((side) => <span className="bank-history-status" key={side}><strong>{labels[side]}</strong> {statusText(payment.statuses[side])}</span>)}
        </li>)}
      </ul>}
      {(historyBefore !== null || account.next_payment_before != null) && <div className="control-group" aria-label="Payment history pages">
        {historyBefore !== null && <button type="button" className="btn btn-outline btn-sm" onClick={() => setHistoryBefore(null)}>Latest payments</button>}
        {account.next_payment_before != null && <button type="button" className="btn btn-outline btn-sm" onClick={() => setHistoryBefore(account.next_payment_before ?? null)}>Older payments</button>}
      </div>}
    </>}
    {accessNotice && <p role="alert" className="notice notice-error">{accessNotice}</p>}
    {error && <p role="alert" className="notice notice-error">{error}</p>}
  </section>;
}

function Administrator({ hosted, onAdmin, openResearch }: { hosted: boolean; onAdmin: () => void; openResearch: () => void }) {
  const [ready, setReady] = useState(false);
  const [manual, setManual] = useState<ManualAccounts | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [account, setAccount] = useState("");
  const [name, setName] = useState("");
  const [issued, setIssued] = useState<{ label: string; code: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    const [list, accounts] = await Promise.all([
      requestJson<Profile[]>("/api/bank/admin/profiles"),
      requestJson<ManualAccounts>("/api/bank/admin/accounts"),
    ]);
    setProfiles(list); setManual(accounts);
  }, []);
  useEffect(() => {
    if (hasOwnerSession()) void refresh().then(() => setReady(true)).catch(() => {});
    const expired = (event: Event) => {
      if ((event as CustomEvent).detail !== "banking") return;
      setReady(false); setManual(null); setProfiles([]); setIssued(null);
    };
    window.addEventListener("trustchain-session-expired", expired);
    return () => window.removeEventListener("trustchain-session-expired", expired);
  }, [refresh]);
  const act = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true); setError(""); setIssued(null);
    try { await action(); } catch (err) { setError(message(err)); } finally { setBusy(false); }
  };
  return <section className="panel bank-panel">
    <h2>Session administration</h2>
    {!ready ? <CodeForm label={hosted ? "Hosted operator access code" : "Local administrator code"} login={async (value, _account, progress, signal) => {
      await claimLiveSession(value, progress, signal); await refresh(); setReady(true); onAdmin();
    }} /> : <>
      <p>Open the protected network to manage processing and inspect settlement or trust evidence.</p>
      <div className="control-group">
        <button type="button" className="btn btn-outline" onClick={openResearch}>Open research controls</button>
        <button type="button" className="btn btn-outline" onClick={() => void act(async () => {
          await requestJson("/api/bank/admin/logout", { method: "POST" });
          clearOwnerSession(); setReady(false); setManual(null); setProfiles([]); setIssued(null);
          window.dispatchEvent(new CustomEvent("trustchain-session-expired", { detail: "banking" }));
        })}>Sign out</button>
      </div>
      {manual && <ManualAccountControls key={manual.session_id} accounts={manual} refresh={refresh} onCreated={(id) => setAccount(String(id))} />}
      <form className="control-group bank-form" onSubmit={async (event) => {
        event.preventDefault();
        await act(async () => {
          const assigned = await requestJson<Profile & { code: string }>("/api/bank/admin/profiles", {
            method: "POST", body: JSON.stringify({ account_id: Number(account), name: name.trim() }),
          });
          setIssued({ label: `Customer code for ${assigned.name}`, code: assigned.code }); await refresh();
        });
      }}>
        <label>Manual account<select className="select-light" value={account} onChange={(event) => setAccount(event.target.value)}>
          <option value="">Select account</option>{(manual?.accounts.map((item) => item.account_id) ?? []).map((id) => <option key={id} value={id} disabled={profiles.some((item) => item.account_id === id)}>{accountNumber(id)}</option>)}
        </select></label>
        <label>Profile name<input className="input-light" required maxLength={60} value={name} onChange={(event) => setName(event.target.value)} /></label>
        <button className="btn btn-primary" disabled={busy || account === "" || profiles.some((item) => item.account_id === Number(account))}>Assign owner and issue code</button>
      </form>
      <ul>{profiles.map((profile) => <li key={profile.account_id}>{profile.name} · Account {accountNumber(profile.account_id)}{profile.revoked ? " · Access revoked" : ""}{" "}
        <button className="btn btn-outline btn-sm" disabled={busy} onClick={() => void act(async () => {
          await requestJson<void>(`/api/bank/admin/profiles/${profile.account_id}`, { method: "DELETE" }); await refresh();
        })}>Revoke access</button>{" "}
        <button className="btn btn-outline btn-sm" disabled={busy} onClick={() => void act(async () => {
          const result = await requestJson<{code: string}>(`/api/bank/admin/profiles/${profile.account_id}/rotate`, { method: "POST" });
          setIssued({ label: `New private code for ${profile.name}`, code: result.code }); await refresh();
        })}>Rotate code</button></li>)}</ul>
      {issued && <p className="notice bank-code"><strong>{issued.label}</strong><br /><code>{issued.code}</code></p>}
      <DetailSection className="view-details" title={<>Suspend the protected network</>}>
        <p>Suspension releases the slot. Saved accounts, pending payments and trust are restored next time.</p>
        <button type="button" className="btn btn-outline" disabled={busy} onClick={() => void act(async () => {
          if (!window.confirm("Suspend the protected Banking network? Active sessions will need to sign in again.")) return;
          await requestJson("/api/bank/admin/session", { method: "DELETE" });
          clearOwnerSession(); setReady(false); setManual(null); setProfiles([]);
          window.dispatchEvent(new CustomEvent("trustchain-session-expired", { detail: "banking" }));
        })}>Suspend Banking network</button>
      </DetailSection>
    </>}
    {error && <p role="alert">{error}</p>}
    <p className="payment-hint">Sign-out preserves accounts, balances and history. Newly issued codes are shown once.</p>
  </section>;
}

function ManualAccountControls({ accounts, refresh, onCreated }: {
  accounts: ManualAccounts; refresh: () => Promise<void>; onCreated: (id: number) => void;
}) {
  const [sender, setSender] = useState("0");
  const [recipient, setRecipient] = useState("");
  const [funds, setFunds] = useState("100.00");
  const [receipt, setReceipt] = useState<PaymentReceipt | null>(null);
  const [paymentId, setPaymentId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const requestKey = useRef<{ input: string; key: string } | null>(null);
  const creationKey = useRef<string | null>(null);
  const [whole, fraction = ""] = funds.split(".");
  const minor = /^\d+(?:\.\d{1,2})?$/.test(funds) ? Number(whole) * 100 + Number(fraction.padEnd(2, "0")) : 0;
  const ready = accounts.mode === "individual";
  const unresolved = paymentId != null && (!receipt || policies.some((side) => !receipt.sides[side].resolved));

  useEffect(() => {
    if (paymentId == null) return;
    let live = true;
    let timer: number;
    const poll = async () => {
      try {
        const latest = await requestJson<PaymentReceipt>(`/api/lab/payments/${paymentId}?session_id=${accounts.session_id}`);
        if (!live) return;
        setReceipt(latest);
        if (policies.some((side) => !latest.sides[side].resolved)) timer = window.setTimeout(poll, 1200);
      } catch (err) { if (live) setError(message(err)); }
    };
    void poll();
    return () => { live = false; window.clearTimeout(timer); };
  }, [accounts.session_id, paymentId]);

  useEffect(() => {
    if (receipt && policies.every((side) => receipt.sides[side].resolved)) void refresh().catch(() => {});
  }, [receipt, refresh]);

  async function perform(action: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError("");
    try { await action(); } catch (err) {
      if (err instanceof HttpRequestError && err.status < 500) creationKey.current = null;
      setError(message(err));
    } finally { inFlight.current = false; setBusy(false); }
  }

  return <section className="bank-manual">
    <h3>Manual-only accounts</h3>
    <p>New accounts start at zero on both ledgers and receive no scheduled traffic or synthetic income. Funding uses a real paired transfer from the selected existing account.</p>
    {!ready && <p>Open Individual Mode to create or fund an account.</p>}
    <button type="button" className="btn btn-outline" disabled={busy || !ready} onClick={() => void perform(async () => {
      creationKey.current ??= crypto.randomUUID();
      const result = await requestJson<{ account_id: number }>("/api/bank/admin/accounts", {
        method: "POST", body: JSON.stringify({ session_id: accounts.session_id, key: creationKey.current }),
      });
      creationKey.current = null;
      setRecipient(String(result.account_id)); onCreated(result.account_id);
      await refresh();
    })}>Create zero-balance account</button>
    {accounts.accounts.length > 0 && <>
      <ul className="bank-history">{accounts.accounts.map((item) => <li key={item.account_id}><strong>Account {accountNumber(item.account_id)}</strong>
        {policies.map((side) => <span className="bank-history-status" key={side}><strong>{labels[side]}</strong> {money(item.balances[side].balance_minor)} units</span>)}</li>)}</ul>
      <form className="control-group bank-form" onSubmit={async (event) => {
        event.preventDefault();
        if (!ready || unresolved || !recipient || minor < 10000 || minor > 2000000) return;
        await perform(async () => {
          const input = JSON.stringify([sender, recipient, minor]);
          if (requestKey.current?.input !== input) requestKey.current = { input, key: crypto.randomUUID() };
          const result = await requestJson<{ id: number }>("/api/bank/admin/funding", {
            method: "POST", body: JSON.stringify({ key: requestKey.current.key, session_id: accounts.session_id,
              sender: Number(sender), receiver: Number(recipient), amount_minor: minor }),
          });
          requestKey.current = null; setReceipt(null); setPaymentId(result.id);
        });
      }}>
        <label>Funding source<select className="select-light" value={sender} onChange={(event) => setSender(event.target.value)}>
          {Array.from({ length: accounts.original_count }, (_, id) => <option key={id} value={id}>Account {accountNumber(id)}</option>)}
        </select></label>
        <label>Manual-only receiver<select className="select-light" value={recipient} onChange={(event) => setRecipient(event.target.value)} required>
          <option value="">Select account</option>{accounts.accounts.map((item) => <option key={item.account_id} value={item.account_id}>Account {accountNumber(item.account_id)}</option>)}
        </select></label>
        <label>Funding amount<input className="input-light" inputMode="decimal" value={funds} onChange={(event) => setFunds(event.target.value)} required /></label>
        <button className="btn btn-primary" disabled={!ready || busy || unresolved || !recipient || minor < 10000 || minor > 2000000}>Authorize paired funding</button>
      </form>
      <p className="payment-hint">Funding fee {money(accounts.fee_minor)} units per committed ledger.
        {minor >= 10000 && minor <= 2000000 && ` Total debit per committed ledger ${money(minor + accounts.fee_minor)} units.`}</p>
    </>}
    {paymentId != null && <p role="status">Funding payment #{paymentId} · {receipt
      ? policies.map((side) => `${labels[side]} ${statusText(receipt.sides[side].status)}`).join(" · ") : "Pending"}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
