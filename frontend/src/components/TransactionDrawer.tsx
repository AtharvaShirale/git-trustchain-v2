import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { X } from "lucide-react";
import { fixed, paymentDate, units, useApi } from "../api/client";
import type { CustomerPayment, Decision, Receipt } from "../api/client";
import { LoadState, Pager, Status, Table } from "./BankingShared";

function Drawer({ children, close }: { children: ReactNode; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const panel = dialog.current!;
    const previous = document.activeElement;
    const root = document.documentElement;
    const overflow = root.style.overflow;
    root.style.overflow = "hidden";
    panel.showModal();
    closeButton.current?.focus();
    return () => {
      panel.close();
      root.style.overflow = overflow;
      if (previous instanceof HTMLElement) previous.focus({ preventScroll: true });
    };
  }, []);
  return <dialog ref={dialog} className="payment-drawer" aria-labelledby="transaction-heading"
    onCancel={event => { event.preventDefault(); close(); }}
    onClick={event => {
      if (event.target !== event.currentTarget) return;
      const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect();
      if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) close();
    }}>
    <header className="drawer-header">
      <h2 id="transaction-heading">Transaction details</h2>
      <button className="drawer-close" ref={closeButton} type="button" aria-label="Close transaction details" onClick={close}><X size={20} /></button>
    </header>
    <div className="drawer-body">{children}</div>
  </dialog>;
}

function PaymentSummary({ payment }: { payment: Pick<CustomerPayment, "tx_id" | "amount" | "settled"> }) {
  return <div className="drawer-summary">
    <div><small>#{payment.tx_id}</small><strong>{units(payment.amount)}</strong></div>
    <Status text={payment.settled ? "Settled" : "Not settled"} good={payment.settled} />
  </div>;
}

function Parties({ payment }: { payment: Pick<CustomerPayment, "sender" | "receiver" | "sender_name" | "receiver_name" | "timestamp"> }) {
  return <>
    <div><dt>Sender</dt><dd>{payment.sender_name} (#{payment.sender})</dd></div>
    <div><dt>Receiver</dt><dd>{payment.receiver_name} (#{payment.receiver})</dd></div>
    {payment.timestamp != null && <div><dt>Recorded at</dt><dd>{paymentDate(payment.timestamp)}</dd></div>}
  </>;
}

export function CustomerDrawer({ id, account, close }: { id: number; account: number; close: () => void }) {
  const detail = useApi<CustomerPayment>("/user/transactions/" + id + "?account_id=" + account);
  const payment = detail.data;
  return <Drawer close={close}>
    <LoadState error={detail.error} pending={!payment} retry={detail.reload} />
    {payment && <>
      <PaymentSummary payment={payment} />
      <dl className="drawer-facts"><Parties payment={payment} />
        {payment.fee != null && <div><dt>Settlement fee</dt><dd>{units(payment.fee)}</dd></div>}
        {payment.balance_after != null && <div><dt>Your balance after this payment</dt><dd>{units(payment.balance_after)}</dd></div>}
      </dl>
    </>}
  </Drawer>;
}

function Tally({ title, side }: { title: string; side: Decision }) {
  return <div className="drawer-tally">
    <h4>{title} <Status text={side.outcome} good={side.outcome === "accepted"} /></h4>
    <p>{side.yes_votes} yes · {side.no_votes} no · {side.nota_votes} abstained</p>
    {side.decided_weight != null && <p>{side.decided_weight > 0 ?
      <>{(side.yes_share * 100).toFixed(2)}% approval weight{side.threshold != null && " · " + (side.threshold * 100).toFixed(2) + "% required"}</> :
      "No voting weight recorded"} </p>}
    {side.yes_weight != null && side.no_weight != null && <p>Yes weight {fixed(side.yes_weight)} · No weight {fixed(side.no_weight)}</p>}
    {side.decision_ms != null && <p>Decision time {side.decision_ms.toFixed(1)} ms</p>}
    {side.final_reason && <p>{side.final_reason}</p>}
  </div>;
}

function AdminEvidence({ payment }: { payment: Receipt }) {
  const [offset, setOffset] = useState(0);
  const votes = payment.trustchain.votes ?? [];
  return <>
    <PaymentSummary payment={payment} />
    <dl className="drawer-facts"><Parties payment={{ ...payment, timestamp: payment.timestamp ?? null }} />
      <div><dt>Proposal</dt><dd>{payment.validity ? "Valid" : "Invalid"}</dd></div>
      <div><dt>Seed</dt><dd>{payment.seed}</dd></div>
      {payment.sender_balance != null && <div><dt>Sender balance after</dt><dd>{units(payment.sender_balance)}</dd></div>}
      {payment.receiver_balance != null && <div><dt>Receiver balance after</dt><dd>{units(payment.receiver_balance)}</dd></div>}
      {payment.model_version && <div><dt>Model</dt><dd>{payment.model_version}</dd></div>}
      {payment.ml_scored_voters != null && <div><dt>Validators scored</dt><dd>{payment.ml_scored_voters}</dd></div>}
    </dl>
    {payment.overdraft && <p className="drawer-warning">Settled overdraft. Approving votes contribute to the Doubt List.</p>}
    {payment.settled && !payment.validity && <p className="drawer-warning">An invalid proposal settled in the simulation.</p>}
    <section className="drawer-section"><h3>Consensus</h3>
      <Tally title="Traditional PoS" side={payment.traditional} />
      <Tally title="TrustChain settlement" side={payment.trustchain} />
    </section>
    <section className="drawer-section"><h3>Validator votes</h3>
      {votes.length ? <>
        <Table label="Validator votes" headers={["ID", "Vote", "Response (ms)", "Raw stake", "Prior trust", "Weight"]}>
          {votes.slice(offset, offset + 20).map(vote => <tr key={vote.v_id}><td>{vote.v_id}</td><td>{vote.vote === "Null" ? "Abstained" : vote.vote}</td>
            <td>{vote.latency_ms?.toFixed(1) ?? "—"}</td><td>{fixed(vote.raw_stake)}</td><td>{fixed(vote.trust)}</td><td>{fixed(vote.new_stake)}</td></tr>)}
        </Table>
        <Pager offset={offset} size={20} total={votes.length} move={setOffset} />
      </> : <p>No validator votes recorded.</p>}
    </section>
  </>;
}

export function AdminDrawer({ id, initial, close }: { id: number; initial?: Receipt; close: () => void }) {
  const detail = useApi<Receipt>(initial ? null : "/admin/transaction/" + id);
  const payment = initial ?? detail.data;
  return <Drawer close={close}>
    <LoadState error={detail.error} pending={!payment} retry={detail.reload} />
    {payment && <AdminEvidence key={payment.tx_id} payment={payment} />}
  </Drawer>;
}
