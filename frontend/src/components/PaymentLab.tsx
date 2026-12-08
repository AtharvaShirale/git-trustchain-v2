import { DetailSection } from "./DetailSection";
import { useEffect, useRef, useState } from "react";
import { api, HttpRequestError } from "../api/client";
import type { LabAccount, LabMode, LabState, PaymentReceipt, PaymentVote, SystemSide, ValidatorDetail } from "../types";

const sides: SystemSide[] = ["traditional", "trustchain"];
const sideName = { traditional: "Traditional PoS", trustchain: "TrustChain" };
const account = (n: number) => String(n).padStart(3, "0");
const units = (minor: number) => (minor / 100).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const time = (value: number | null) => value == null ? "—" : value >= 1000 ? `${(value / 1000).toFixed(3)} s` : `${value.toFixed(2)} ms`;
const percent = (value: number) => value > 0 && value < .000000001 ? "<0.0000001%" : `${(value * 100).toFixed(6)}%`;
const delta = (value: number) => `${value > 0 ? "+" : ""}${value.toFixed(8)}`;
const balanceDelta = (value: number) => `${value < 0 ? "−" : value > 0 ? "+" : ""}${units(Math.abs(value))}`;
const last = <T,>(items?: T[]): T | undefined => items?.[items.length - 1];
const outcome = (n: number) => n === 1 ? "Accepted" : n === 0 ? "Rejected" : "Undecided";
const checks = ["invalid_parties", "invalid_amount", "duplicate_tx", "invalid_signature", "sender_inactive", "nonce_mismatch", "insufficient_balance", "receiver_inactive", "daily_limit_exceeded"];
const checkLabels = ["Parties", "Amount and fee", "Duplicate ID", "Signature", "Sender activity", "Nonce", "Balance", "Receiver activity", "Daily limit"];
function checkTrace(reason: string | null) {
  if (reason === null) return <p>Not run. Consensus must accept an attempt before the ledger checks it.</p>;
  const failed = checks.indexOf(reason);
  if (reason !== "none" && failed < 0) return <p>{reason.replace(/_/g, " ")}</p>;
  return <ul className="receipt-checks">{checkLabels.map((label, index) => {
    const state = failed < 0 || index < failed ? "Passed" : index === failed ? "Failed" : "Skipped";
    return <li key={label}><span>{label}</span><span data-state={state}>{state}</span></li>;
  })}</ul>;
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return <div><dt>{label}</dt><dd>{value}</dd></div>;
}

const labelStatus = (status: string) => status.replace(/_/g, " ");
const validationOutcome = (reason: string | null) =>
  reason === null ? "Not run" : reason === "none" ? "Passed" : "Failed";

export function PaymentLab({ refreshExplorer, sessionGeneration, protectedNetwork }: {
  refreshExplorer: () => Promise<void>;
  sessionGeneration?: string;
  protectedNetwork?: boolean;
}) {
  const [state, setState] = useState<LabState | null>(null);
  const [sender, setSender] = useState("0");
  const [receiver, setReceiver] = useState("1");
  const [amount, setAmount] = useState("100.00");
  const [balances, setBalances] = useState<{ session: string; sender: LabAccount; receiver: LabAccount } | null>(null);
  const [balanceError, setBalanceError] = useState("");
  const [watchValidator, setWatchValidator] = useState("0");
  const [picked, setPicked] = useState<number | null>(null);
  const [receiptId, setReceiptId] = useState("");
  const [receipt, setReceipt] = useState<PaymentReceipt | null>(null);
  const [evidence, setEvidence] = useState<{ side: SystemSide; attempt: number; offset: number } | null>(null);
  const [votes, setVotes] = useState<{ items: PaymentVote[]; total: number } | null>(null);
  const [validator, setValidator] = useState<ValidatorDetail | null>(null);
  const [trustOpen, setTrustOpen] = useState(false);
  const [validatorId, setValidatorId] = useState<number | null>(null);
  const [validationSide, setValidationSide] = useState<SystemSide>("trustchain");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const actionInFlight = useRef(false);
  const resolvedReceipt = useRef<{ session: string; value: PaymentReceipt } | null>(null);
  const pendingKey = "trustchain-pending-research-payment";
  const running = ["running", "starting", "warmup"].includes(state?.status ?? "");
  const sessionId = state?.session_id;

  useEffect(() => {
    if (busy) return;
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    let revision: string | undefined;
    let retries = 0;
    const poll = async () => {
      try {
        const latest = await api.lab();
        const cached = resolvedReceipt.current;
        const selected = picked != null && latest.session_id === sessionId && (protectedNetwork || latest.payment_ids.includes(picked))
          ? cached?.session === latest.session_id && cached.value.id === picked
            ? cached.value : await api.receipt(latest.session_id, picked)
          : null;
        if (!current || actionInFlight.current) return;
        if (selected && sides.every(side => selected.sides[side].resolved)) {
          resolvedReceipt.current = { session: latest.session_id, value: selected };
        }
        setState(latest);
        setReceipt(selected);
        if (picked != null && !selected) {
          setPicked(null);
          setEvidence(null);
          setVotes(null);
          setValidatorId(null);
          setValidator(null);
        }
        const active = ["starting", "running", "warmup"].includes(latest.status);
        const nextRevision = `${latest.session_id}:${latest.slot}:${latest.payment_ids.length}`;
        if (!active && (running || (revision !== undefined && revision !== nextRevision))) void refreshExplorer();
        revision = nextRevision;
        retries = 0;
        timer = setTimeout(poll, active ? 1200 : 2800);
      } catch (err) {
        if (current && !actionInFlight.current) {
          setError(err instanceof Error ? err.message : String(err));
          if (!(err instanceof HttpRequestError && err.status === 401) && retries < 5) {
            timer = setTimeout(poll, 1000 * 2 ** retries++);
          }
        }
      }
    };
    void poll();
    return () => { current = false; clearTimeout(timer); };
  }, [picked, running, refreshExplorer, sessionId, sessionGeneration, busy, protectedNetwork]);

  useEffect(() => {
    if (!state?.mode || !sessionId) return;
    let current = true;
    setBalanceError("");
    const selectedSender = api.labAccount(sessionId, Number(sender));
    const selectedReceiver = sender === receiver ? selectedSender : api.labAccount(sessionId, Number(receiver));
    Promise.all([selectedSender, selectedReceiver])
      .then(([source, destination]) => {
        if (current) setBalances({ session: sessionId, sender: source, receiver: destination });
      })
      .catch((err: Error) => {
        if (current) { setBalances(null); setBalanceError(err.message); }
      });
    return () => { current = false; };
  }, [sessionId, state?.mode, state?.slot, state?.payment_ids.length, sender, receiver]);

  const selectPayment = (id: number | null) => {
    setPicked(id);
    setEvidence(null);
    setVotes(null);
  };

  useEffect(() => {
    if (!evidence || picked == null || !sessionId) return;
    let current = true;
    api.paymentVotes(sessionId, picked, evidence.side, evidence.attempt, evidence.offset)
      .then((data) => { if (current) setVotes(data); })
      .catch((err: Error) => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [evidence, picked, sessionId]);

  useEffect(() => {
    if (validatorId == null) return;
    let current = true;
    api.validatorDetail(validatorId, validationSide)
      .then((data) => { if (current) setValidator(data); })
      .catch((err: Error) => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [validatorId, validationSide, state?.trust_version, state?.session_id, receipt?.sides.trustchain.attempts.length, receipt?.sides.traditional.attempts.length]);

  const action = async (work: () => Promise<void>) => {
    if (actionInFlight.current) return;
    actionInFlight.current = true;
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      actionInFlight.current = false;
      setBusy(false);
    }
  };
  const changeMode = (mode: LabMode) => action(async () => {
    if (state && !state.mode && state.slot > 0 &&
        !window.confirm("Open a payment lab? This starts a new temporary research run and replaces the current research simulation.")) return;
    const next = await api.labMode(mode);
    setState(next);
    if (next.session_id !== state?.session_id) {
      setPicked(null);
      setReceipt(null);
      setEvidence(null);
      setValidatorId(null);
    }
    void refreshExplorer();
  });
  const submit = () => action(async () => {
    if (!state?.mode) return;
    if (!/^\d+(?:\.\d{1,2})?$/.test(amount)) throw new Error("Enter an amount with up to two decimal places.");
    const [whole, fraction = ""] = amount.split(".");
    const minor = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
    const input = JSON.stringify([state.session_id, sender, receiver, minor]);
    let prior: { input: string; key: string; session: string } | null = null;
    try { prior = JSON.parse(sessionStorage.getItem(pendingKey) ?? "null"); } catch { /* ignore stale storage */ }
    if (prior?.session === state.session_id && prior.input !== input) {
      const previous = await api.paymentSubmission(state.session_id, prior.key);
      if (previous.id !== null) selectPayment(previous.id);
      sessionStorage.removeItem(pendingKey);
      throw new Error(previous.id !== null ? "The earlier submission was recovered. Review it before sending another payment." :
        "The earlier request was not accepted. Confirm the current payment by sending again.");
    }
    const key = prior?.input === input ? prior.key : crypto.randomUUID();
    sessionStorage.setItem(pendingKey, JSON.stringify({ input, key, session: state.session_id }));
    let id = prior?.input === input ? (await api.paymentSubmission(state.session_id, key)).id : null;
    if (id === null) {
      try {
        id = (await api.submitPayment(state.session_id, key, Number(sender), Number(receiver), minor)).id;
      } catch (error) {
        if (error instanceof HttpRequestError && error.status < 500) {
          sessionStorage.removeItem(pendingKey);
          throw error;
        }
        id = (await api.paymentSubmission(state.session_id, key)).id;
        if (id === null) throw new Error("The payment result is uncertain. Send again to check the same submission.");
      }
    }
    sessionStorage.removeItem(pendingKey);
    selectPayment(id);
    if (state.mode === "individual") setState(await api.runLab(state.session_id, "payment", id));
    else setState(await api.lab());
  });
  const run = (target: "payment" | "trust" | "prepare") => action(async () => {
    if (state) setState(await api.runLab(state.session_id, target, target === "payment" ? picked ?? undefined : undefined));
  });

  const selectedAccounts = balances?.session === sessionId && balances?.sender.account_id === Number(sender)
    && balances?.receiver.account_id === Number(receiver) ? balances : null;
  const amountMinor = /^\d+(?:\.\d{1,2})?$/.test(amount) ? Math.round(Number(amount) * 100) : null;
  const pendingIndividual = state?.pending_individual_payment ?? false;
  const latestTrust = last(validator?.trust_history);
  const traditionalAttempt = last(receipt?.sides.traditional.attempts);
  const trustAttempt = last(receipt?.sides.trustchain.attempts);
  return <section className="panel" aria-label="Payment lab" style={{ marginBottom: 16 }}>
    <div className="panel-header"><h2 className="panel-title">Make a Transaction</h2></div>
    <p className="payment-hint">Send one payment through both ledgers and compare the actual result.</p>
    <div className="control-group">
      <button type="button" aria-pressed={state?.mode === "individual"} className={state?.mode !== "continuous" ? "btn btn-primary" : "btn btn-outline"} disabled={busy} onClick={() => void changeMode("individual")}>Individual Mode</button>
      <button type="button" aria-pressed={state?.mode === "continuous"} className={state?.mode === "continuous" ? "btn btn-primary" : "btn btn-outline"} disabled={busy} onClick={() => void changeMode("continuous")}>Continuous Mode</button>
      {state?.mode === "continuous" && <>
        <button type="button" className="btn btn-outline" disabled={busy || running || !state.auto_remaining} onClick={() => void action(async () => { await api.start(); setState(await api.lab()); })}>Start automatic traffic</button>
        <button type="button" className="btn btn-outline" disabled={busy || !running} onClick={() => void action(async () => { await api.pause(); setState(await api.lab()); })}>Pause</button>
      </>}
      {state?.mode && !protectedNetwork && <button type="button" className="btn btn-outline" disabled={busy} onClick={() => {
        if (!window.confirm("End this lab and clear its session payments?")) return;
        void action(async () => {
          setState(await api.endLab(state.session_id));
          setPicked(null);
          setEvidence(null);
          setVotes(null);
          setReceipt(null);
          setValidatorId(null);
          setValidator(null);
          void refreshExplorer();
        });
      }}>End lab</button>}
    </div>
    {!state?.mode && <p>Choose Individual Mode to get started. Continuous Mode adds scheduled traffic and keeps the fixed learning window.</p>}
    {state?.mode && <>
      <DetailSection className="lab-session-details" title={<>Session and scheduled traffic</>}>
      <dl className="receipt-metrics" aria-label="Lab session">
        <Metric label="Session status" value={labelStatus(state.status)} />
        <Metric label="Slot" value={state.slot.toLocaleString()} />
        <Metric label="Transfer fee" value={state.transfer_fee_minor == null ? "—" : `${units(state.transfer_fee_minor)} units`} />
        <Metric label="Trust version" value={state.trust_version} />
        <Metric label="TrustChain voting attempts" value={state.attempts.toLocaleString()} />
        <Metric label="Attempts to next fixed update" value={state.attempts_to_next_update.toLocaleString()} />
        <Metric label="Scheduled arrivals admitted" value={state.automatic_admitted.toLocaleString()} />
        <Metric label="Scheduled outstanding · Traditional PoS" value={state.scheduled_pending.traditional.toLocaleString()} />
        <Metric label="Scheduled outstanding · TrustChain" value={state.scheduled_pending.trustchain.toLocaleString()} />
        <Metric label="Manual payments submitted" value={state.payment_count ?? state.payment_ids.length} />
      </dl>
      <p>Outstanding requests keep their queue positions. Individual Mode admits new scheduled requests during preparation or explicit advancement only.</p>
      </DetailSection>
      {state.error_message && <p role="alert" className="notice notice-error">{state.error_message}</p>}
      {state.mode === "individual" && <div className="notice">
        <p><strong>{state.run_target === "prepare" ? "Preparing learned trust…" :
          state.trust_version ? (state.model_available ? "Learned trust ready" : "Heuristic trust active") : "Stake-only prior"}</strong></p>
        <p>{state.attempts.toLocaleString()} TrustChain voting attempts · {state.attempts_to_next_update.toLocaleString()} to the next fixed update. Existing queued requests can still affect balances and finality.</p>
        {state.trust_version === 0 && <progress aria-label="Learned trust preparation"
          max={state.attempts + state.attempts_to_next_update} value={state.attempts} />}
        {state.model_available && state.trust_version === 0 && !pendingIndividual && state.auto_remaining > 0 &&
          <button type="button" className="btn btn-primary" disabled={busy || running} onClick={() => void run("prepare")}>Prepare learned trust</button>}
        {running && (state.run_target === "prepare" || state.run_target === "trust") &&
          <button type="button" className="btn btn-outline" disabled={busy} onClick={() => void action(async () => { await api.pause(); setState(await api.lab()); })}>Pause network advancement</button>}
        {state.prepared_at_slot != null && <p>Prepared for slot {state.prepared_at_slot.toLocaleString()}.</p>}
      </div>}
      {!state.model_available && <div className="notice">The trained model is unavailable. This session uses the heuristic fallback.</div>}
      {state.mode === "continuous" && !state.auto_remaining && <div className="notice">The scheduled automatic requests have all arrived. Any remaining queued requests still follow the normal proposer rules.</div>}
      <form className="control-group" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <label>Sender account <select className="select-light" value={sender} onChange={(e) => setSender(e.target.value)}>{[...Array.from({ length: 300 }, (_, i) => i), ...(state.mode === "individual" ? state.manual_accounts : [])].map((i) => <option key={i} value={i}>{account(i)}{i === 0 ? " · Demo sender" : i === 1 ? " · Demo receiver" : ""}</option>)}</select></label>
        <label>Receiver <select className="select-light" value={receiver} onChange={(e) => setReceiver(e.target.value)}>{[...Array.from({ length: 300 }, (_, i) => i), ...(state.mode === "individual" ? state.manual_accounts : [])].map((i) => <option key={i} value={i}>{account(i)}{i === 0 ? " · Demo sender" : i === 1 ? " · Demo receiver" : ""}</option>)}</select></label>
        <label>Amount (units) <input className="input-light" value={amount} inputMode="decimal" onChange={(e) => setAmount(e.target.value)} required /></label>
        <button type="submit" className="btn btn-primary" disabled={busy || sender === receiver || (!protectedNetwork && state.payment_ids.length >= 96) || (state.mode === "individual" && (running || (pendingIndividual && picked !== null)))}>{state.mode === "individual" ? "Send Payment" : "Queue payment"}</button>
      </form>
      <p className="payment-hint">Fee {state.transfer_fee_minor == null ? "—" : units(state.transfer_fee_minor)} units per committed ledger.
        {amountMinor !== null && amountMinor >= 10000 && amountMinor <= 2000000 && state.transfer_fee_minor != null
          ? ` Total debit if committed ${units(amountMinor + state.transfer_fee_minor)} units.`
          : " Payment amount must be 100 to 20,000 units."}</p>
      <h3>Current account balances</h3>
      {balanceError ? <p role="alert" className="notice notice-error">{balanceError}</p> : selectedAccounts ?
        <div className="table-wrap"><table className="data-table tabular">
          <thead><tr><th scope="col">Ledger</th><th scope="col">Sender balance</th><th scope="col">Sender nonce</th><th scope="col">Receiver balance</th></tr></thead>
          <tbody>{sides.map((side) => <tr key={side}><th scope="row">{sideName[side]}</th>
            <td>{units(selectedAccounts.sender.balances[side].balance_minor)} units</td>
            <td>{selectedAccounts.sender.balances[side].nonce}</td>
            <td>{units(selectedAccounts.receiver.balances[side].balance_minor)} units</td></tr>)}</tbody>
        </table></div> : <p role="status">Loading account balances…</p>}
      {selectedAccounts && <DetailSection title={<>Manual payment history for account {sender.padStart(3, "0")}</>}>
        {selectedAccounts.sender.payments.length ? <div className="table-wrap"><table className="data-table tabular">
          <thead><tr><th scope="col">Payment</th><th scope="col">Direction</th><th scope="col">Amount</th><th scope="col">Traditional PoS</th><th scope="col">TrustChain</th></tr></thead>
          <tbody>{selectedAccounts.sender.payments.map((payment) => <tr key={payment.id}>
            <td><button type="button" className="btn btn-outline btn-sm" onClick={() => selectPayment(payment.id)}>#{payment.id}</button></td>
            <td>{payment.sender === Number(sender) ? `To ${account(payment.receiver)}` : `From ${account(payment.sender)}`}</td>
            <td>{units(payment.amount_minor)} units</td><td>{labelStatus(payment.statuses.traditional)}</td><td>{labelStatus(payment.statuses.trustchain)}</td>
          </tr>)}</tbody>
        </table></div> : <p>No manual payments involving this account.</p>}
      </DetailSection>}
      {sender === receiver && <p className="payment-hint">Choose two different accounts to submit a payment.</p>}
      {!protectedNetwork && state.payment_ids.length >= 96 && <p className="payment-hint">This lab has reached its 96-payment limit.</p>}
      {state.mode === "individual" && running && <p className="payment-hint">Wait for the current run to stop before submitting another individual payment.</p>}
      {pendingIndividual && !running && <p className="payment-hint">Select the pending payment and run it to resolution before submitting another.</p>}
      <DetailSection title={<>Payment lookup and optional network advancement</>}>
      <div className="control-group">
        <label>Payment <select aria-label="Payment" className="select-light" value={picked ?? ""} onChange={(e) => selectPayment(e.target.value ? Number(e.target.value) : null)}><option value="">Select a payment</option>{state.payment_ids.map((id) => <option key={id} value={id}>#{id}</option>)}</select></label>
        <button type="button" className="btn btn-outline" disabled={busy || picked == null || Boolean(receipt && sides.every((side) => receipt.sides[side].resolved))} onClick={() => void run("payment")}>Run until payment resolves</button>
        <button type="button" className="btn btn-outline" disabled={busy || running || pendingIndividual || (!state.auto_remaining && state.mode === "individual") || (state.mode === "individual" && (!state.model_available || !state.trust_version))} onClick={() => void run("trust")}>{state.mode === "individual" ? "Advance scheduled traffic to next trust update" : "Run until next trust update"}</button>
      </div>
      {protectedNetwork && <form className="control-group" onSubmit={(event) => {
        event.preventDefault();
        const id = Number(receiptId);
        if (Number.isSafeInteger(id) && id > 0 && id <= 2147483647) selectPayment(id);
      }}>
        <label>Archived receipt ID<input className="input-light" type="number" min={1} max={2147483647} step={1}
          required value={receiptId} onChange={(event) => setReceiptId(event.target.value)} /></label>
        <button type="submit" className="btn btn-outline" disabled={busy}>Open receipt</button>
      </form>}
      </DetailSection>
    </>}
    {error && <div role="alert" className="notice notice-error">{error}</div>}
    {receipt?.id === picked && receipt && <div className="payment-receipt">
      <h3>Payment #{receipt.id} · {account(receipt.sender)} to {account(receipt.receiver)} · {units(receipt.amount_minor)} units</h3>
      <p>Admitted at {time(receipt.arrival_ms)} · Fee {units(receipt.fee_minor)} units per committed ledger</p>
      {traditionalAttempt && trustAttempt && <p className="payment-hint">
        {traditionalAttempt.slot !== trustAttempt.slot
          ? `Last attempts used different slots · Traditional PoS ${traditionalAttempt.slot} · TrustChain ${trustAttempt.slot}.`
          : traditionalAttempt.shared_draw != null && trustAttempt.shared_draw != null
            ? `Both last attempts used slot ${trustAttempt.slot} and shared draw ${trustAttempt.shared_draw.toFixed(8)}.`
            : "Both last attempts were in the same slot. Argmax selection uses no random draw."}
      </p>}
      {sides.every(side => receipt.sides[side].resolved) &&
        receipt.sides.traditional.status === receipt.sides.trustchain.status &&
        <p className="payment-hint">Both ledgers reached the same outcome. Trust changes proposer selection while both networks apply the same voting and settlement rules.</p>}
      <div className="grid-2 lab-result-pair">{sides.map((side) => {
        const data = receipt.sides[side];
        const attempt = last(data.attempts);
        return <div key={side} className="panel">
          <div className="receipt-status">
            <h4>{sideName[side]}</h4>
            <span className={`badge ${data.status === "committed" ? "badge-accept" : data.status === "expired" || data.status === "rejected" ? "badge-reject" : "badge-pending"}`}>{labelStatus(data.status)}</span>
          </div>
          {data.expiration_reason && <p>Expired after reaching the {data.expiration_reason === "age_limit" ? "slot age" : "attempt"} limit.</p>}
          <dl className="receipt-metrics">
            <Metric label="Inclusion delay" value={time(data.inclusion_delay_ms)} />
            <Metric label="Finality" value={time(data.finality_ms)} />
            <Metric label="Attempts" value={data.attempts.length} />
            <Metric label="Last proposer" value={attempt ? `Validator ${account(attempt.proposer_id)}` : "—"} />
            <Metric label="Trust version at draw" value={attempt?.trust_version ?? "—"} />
            <Metric label="Selection probability" value={attempt ? percent(attempt.proposer_probability) : "—"} />
            {side === "trustchain" && <Metric label="Effective proposer trust" value={attempt ? attempt.proposer_effective_trust.toFixed(4) : "—"} />}
            {attempt && <Metric label="Sender balance after attempt" value={`${units(attempt.after.sender.balance_minor)} units`} />}
            {attempt && <Metric label="Receiver balance after attempt" value={`${units(attempt.after.receiver.balance_minor)} units`} />}
          </dl>
          {attempt && data.status === "committed" && <p className="lab-settlement">At settlement · Sender {balanceDelta(attempt.after.sender.balance_minor - attempt.before.sender.balance_minor)} · Receiver {balanceDelta(attempt.after.receiver.balance_minor - attempt.before.receiver.balance_minor)} units</p>}
          {data.resolved && data.status !== "committed" && <p>This payment made no ledger transfer.</p>}
          {data.resolved && data.transaction?.failure_reason && data.transaction.failure_reason !== "none" &&
            <p>Validation reason: {data.transaction.failure_reason.replace(/_/g, " ")}.</p>}
          <DetailSection title={<>Proposer, validation and voting evidence</>}>
          {data.attempts.length === 0 && <p>No voting attempts recorded yet.</p>}
          {data.attempts.map((attempt, i) => <DetailSection key={i} title={<>Attempt {i + 1} · Slot {attempt.slot} · {outcome(attempt.outcome)} · {labelStatus(attempt.status)}</>}>
            <dl className="receipt-metrics">
              <Metric label="Proposer" value={account(attempt.proposer_id)} />
              <Metric label="Raw stake" value={attempt.proposer_raw_stake.toLocaleString()} />
              <Metric label="Same proposer, stake-only baseline" value={percent(attempt.stake_only_probability)} />
              <Metric label="Slot draw" value={attempt.shared_draw == null ? "Argmax" : attempt.shared_draw.toFixed(8)} />
              <Metric label="Trust used in draw" value={attempt.proposer_effective_trust.toFixed(6)} />
              <Metric label="Proposer weight" value={attempt.proposer_weight.toFixed(4)} />
              <Metric label="Selection probability" value={percent(attempt.proposer_probability)} />
              <Metric label="Trust version" value={attempt.trust_version} />
              <Metric label="Transaction nonce" value={attempt.nonce} />
              <Metric label="Decision from slot start" value={time(attempt.decision_offset_ms)} />
              <Metric label="Voting deadline" value={time(attempt.deadline_ms)} />
              <Metric label="YES / NO raw stake" value={`${attempt.yes_stake_int.toLocaleString()} / ${attempt.no_stake_int.toLocaleString()}`} />
              <Metric label="Active raw stake" value={attempt.total_active_stake_int.toLocaleString()} />
            </dl>
            <div className="table-wrap"><table className="data-table tabular">
              <caption>Historical ledger values at this attempt</caption>
              <thead><tr><th scope="col">Entry</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
              <tbody>
                <tr><th scope="row">Sender balance</th><td>{units(attempt.before.sender.balance_minor)}</td><td>{units(attempt.after.sender.balance_minor)}</td></tr>
                <tr><th scope="row">Receiver balance</th><td>{units(attempt.before.receiver.balance_minor)}</td><td>{units(attempt.after.receiver.balance_minor)}</td></tr>
                <tr><th scope="row">Sender nonce</th><td>{attempt.before.sender.nonce}</td><td>{attempt.after.sender.nonce}</td></tr>
              </tbody>
            </table></div>
            <DetailSection title="Validation checks"><div className="grid-2">
              <div><h4>Block · {validationOutcome(attempt.block_validation)}</h4>{checkTrace(attempt.block_validation)}</div>
              <div><h4>Ledger commit · {validationOutcome(attempt.ledger_validation)}</h4>{checkTrace(attempt.ledger_validation)}</div>
            </div></DetailSection>
            <button type="button" className="btn btn-outline" onClick={() => { setVotes(null); setEvidence({ side, attempt: i, offset: 0 }); }}>Inspect {sideName[side]} validators for attempt {i + 1}</button>
          </DetailSection>)}
          </DetailSection>
        </div>;
      })}</div>
    </div>}
    {evidence && !votes && !error && <p role="status">Loading validator responses…</p>}
    {evidence && votes && <DetailSection initiallyOpen title={<>Validator responses · {sideName[evidence.side]}</>}><div className="table-wrap lab-votes">
      <h3>{sideName[evidence.side]} validator responses · attempt {evidence.attempt + 1}</h3>
      <table className="data-table"><thead><tr><th>Validator</th><th>State</th><th>Vote</th><th>Reply</th><th>At decision</th><th>Agreement</th><th>Raw stake</th><th>Trust</th><th>Weight</th><th>Probability</th></tr></thead>
        <tbody>{votes.items.map((row) => <tr key={row.validator_id}>
          <td><button type="button" className="btn btn-outline btn-sm" onClick={() => { if (validatorId !== row.validator_id || validationSide !== evidence.side) { setValidator(null); setValidationSide(evidence.side); setValidatorId(row.validator_id); setTrustOpen(true); } }}>{account(row.validator_id)}</button></td>
          <td>{!row.active ? "Inactive" : !row.online ? "Offline" : row.on_time ? "On time" : "Late"}</td><td>{row.vote ?? "—"}</td><td>{time(row.reply_ms)}</td><td>{row.counted_at_decision ? "Yes" : "No"}</td>
          <td>{row.agreed_with_consensus == null ? "—" : row.agreed_with_consensus ? "Agreed" : "Disagreed"}</td>
          <td>{row.raw_stake}</td><td>{row.effective_trust.toFixed(4)}</td><td>{row.proposer_weight.toFixed(4)}</td><td>{percent(row.selection_probability)}</td>
        </tr>)}</tbody>
      </table>
      <button type="button" className="btn btn-outline" disabled={evidence.offset === 0} onClick={() => { setVotes(null); setEvidence({ ...evidence, offset: evidence.offset - 50 }); }}>Previous validators</button>
      <button type="button" className="btn btn-outline" disabled={evidence.offset + 50 >= votes.total} onClick={() => { setVotes(null); setEvidence({ ...evidence, offset: evidence.offset + 50 }); }}>Next validators</button>
      <span> {evidence.offset + 1}–{Math.min(evidence.offset + 50, votes.total)} of {votes.total}</span>
    </div></DetailSection>}
    {state?.mode && <DetailSection className="lab-trust" title="Trust analysis" open={trustOpen} onOpenChange={setTrustOpen}>
      {receipt?.id === picked && receipt && <p>
        {receipt.sides.trustchain.attempts.length} voting {receipt.sides.trustchain.attempts.length === 1 ? "attempt" : "attempts"} from this payment · {receipt.network_attempts_since_admission} total TrustChain attempts during processing.{" "}
        {receipt.payment_inference?.status === "model"
          ? `Payment-triggered inference scored ${receipt.payment_inference.scored_validators} validators. Trust version ${receipt.payment_inference.trust_version} applies from slot ${receipt.payment_inference.applied_from_slot}.`
          : receipt.payment_inference?.status === "canonical_fallback"
            ? `Canonical trust fallback applies from slot ${receipt.payment_inference.applied_from_slot}.`
            : receipt.payment_inference?.status === "unavailable" ? "Payment inference was unavailable. Settlement results are recorded."
              : receipt.trust_version_at_resolution != null && (receipt.trust_version_at_resolution !== receipt.trust_version_at_admission
              ? `The fixed observation schedule advanced trust from version ${receipt.trust_version_at_admission} to ${receipt.trust_version_at_resolution}.`
              : "No new trust version was applied for this payment.")}
      </p>}
      <p className="payment-hint">{state.inference_schedule.kind === "payment_adaptive"
        ? `After learned preparation, paired settlement can score the latest ${state.inference_schedule.attempts_per_window.toLocaleString()} attempts. At least ${state.inference_schedule.minimum_validator_votes} on-time attempts and a fresh observation are required per validator. Sparse validators use the fixed-window score.`
        : `Scoring uses completed ${state.inference_schedule.attempts_per_window.toLocaleString()}-attempt windows (EWMA α ${state.inference_schedule.ewma_alpha}).`} Updates take effect from the next slot and change lottery weights only.</p>
      <form className="control-group" onSubmit={(event) => {
        event.preventDefault();
        const id = Number(watchValidator);
        if (validatorId === id && validationSide === "trustchain") return;
        setValidator(null);
        setValidationSide("trustchain");
        setValidatorId(id);
      }}>
        <label>TrustChain validator ID <input className="input-light" type="number" min={0} max={999} step={1} value={watchValidator} onChange={(event) => setWatchValidator(event.target.value)} required /></label>
        <button type="submit" className="btn btn-outline">Inspect learned trust</button>
      </form>
      {picked == null && <p className="payment-hint">Select a submitted payment to run until it resolves or inspect its receipt.</p>}
    {validator && <section>
      <h3>{sideName[validator.system]} · {validator.label}</h3>
      <dl className="receipt-metrics">
        <Metric label="Current trust" value={validator.effective_trust.toFixed(6)} />
        <Metric label="Proposer weight" value={validator.proposer_weight.toFixed(4)} />
        <Metric label="Selection probability" value={percent(validator.selection_probability)} />
      </dl>
      <p>Last fixed observation window {validator.observation_window ?? "—"}. {validator.is_prior && "This score is a prior."}
        {validator.payment_inference && ` Latest payment evidence: ${validator.payment_inference.source.replace(/_/g, " ")} · ${validator.payment_inference.on_time_attempts} on-time attempts.`}</p>
      {latestTrust && latestTrust.inference !== "none" && <>
        <p>Latest trust update · {latestTrust.payment_inference ? "Payment-triggered inference" : latestTrust.inference === "model" ? "Fixed-window inference" : "Heuristic scoring"} · effective from slot {latestTrust.applied_from_slot}</p>
        <dl className="receipt-metrics">
          <Metric label="Predicted unreliability" value={`${latestTrust.previous_p_bad.toFixed(8)} → ${latestTrust.p_bad.toFixed(8)}`} />
          <Metric label="Raw trust" value={`${latestTrust.previous_raw_trust.toFixed(8)} → ${latestTrust.raw_trust.toFixed(8)}`} />
          <Metric label="Smoothed trust" value={`${latestTrust.previous_smoothed_trust.toFixed(8)} → ${latestTrust.smoothed_trust.toFixed(8)}`} />
          <Metric label="Effective trust" value={`${latestTrust.previous_effective_trust.toFixed(8)} → ${latestTrust.effective_trust.toFixed(8)}`} />
          <Metric label="Proposer probability" value={`${percent(latestTrust.previous_selection_probability)} → ${percent(latestTrust.selection_probability)}`} />
        </dl>
        {!latestTrust.payment_inference && <p className="payment-hint">Effective trust change · smoothing toward previous raw trust {delta(latestTrust.smoothing_delta ?? 0)} · new prediction {delta(latestTrust.prediction_delta ?? 0)}
          {Math.abs(latestTrust.initialization_delta ?? 0) > 1e-9 && ` · prior initialization ${delta(latestTrust.initialization_delta ?? 0)}`}
          {Math.abs(latestTrust.floor_or_pinning_delta ?? 0) > 1e-9 && ` · floor or cold-start adjustment ${delta(latestTrust.floor_or_pinning_delta ?? 0)}`}</p>}
      </>}
      <DetailSection title={<>Behavioural factors and full trust history</>}>
      <p>{Object.entries(validator.latest_factors).map(([name, value]) => `${name.replace(/_/g, " ")} ${value}`).join(" · ") || "No completed observation window yet."}</p>
      {validator.trust_history.length > 0 && <div className="table-wrap"><table className="data-table">
        <thead><tr><th>Window</th><th>Applied slot</th><th>Version</th><th>Previous → predicted unreliability</th><th>Previous → effective trust</th><th>Previous → weight</th><th>Previous → probability</th></tr></thead>
        <tbody>{[...validator.trust_history].reverse().map((row, index) => <tr key={`${row.window}-${row.trust_version}-${index}`}>
          <td>{row.window}</td><td>{row.applied_from_slot}</td><td>{row.trust_version}{row.is_prior ? " (prior)" : ""}</td>
          <td>{row.previous_p_bad.toFixed(6)} → {row.p_bad.toFixed(6)}</td>
          <td>{row.previous_effective_trust.toFixed(6)} → {row.effective_trust.toFixed(6)}</td>
          <td>{row.previous_proposer_weight.toFixed(4)} → {row.proposer_weight.toFixed(4)}</td>
          <td>{percent(row.previous_selection_probability)} → {percent(row.selection_probability)}</td>
        </tr>)}</tbody>
      </table></div>}
      </DetailSection>
    </section>}
    </DetailSection>}
  </section>;
}
