import { DetailSection } from "../components/DetailSection";
import React from "react";

export const MethodologyPage: React.FC = () => {
  return (
    <div className="container">
      <h1 className="section-heading">How It Works</h1>
      <p className="section-sub">
        Stake determines voting power. A validator can hold stake and still be slow, offline or
        inconsistent. TrustChain uses observations from earlier slots to adjust its chance of proposing a future block.
      </p>
      <ol className="method-steps">
        <li><strong>Select a proposer.</strong> Traditional PoS draws by stake. TrustChain draws by stake multiplied by effective trust.</li>
        <li><strong>Vote on proposed transactions.</strong> Both systems count on-time votes using raw active stake.</li>
        <li><strong>Settle valid payments.</strong> Each ledger independently checks validity and commits accepted transactions.</li>
        <li><strong>Learn from the evidence.</strong> Completed fixed windows update trust in Automatic and Continuous Mode. In Individual Mode, a settled payment with fresh votes can also trigger eligible updates.</li>
      </ol>
      <p>Public research uses temporary isolated sessions. Protected Banking saves account ownership, both ledgers, payment history and the engine history needed to recover learned trust.</p>
      <DetailSection className="view-details" title={<>Architecture, training and research limitations</>}>

      <div className="panel methodology-diagram" style={{ marginBottom: 18 }}>
        <div className="panel-header">
          <h2 className="panel-title">V2 Slot Lifecycle &amp; Causal Boundary</h2>
        </div>
        <svg className="research-architecture" viewBox="0 0 920 150" style={{ width: "100%", height: "auto", display: "block" }} role="img" aria-label="TrustChain V2 slot pipeline diagram">
          <rect x="8" y="24" width="132" height="58" rx="4" fill="#213D82" />
          <text x="74" y="48" textAnchor="middle" fill="#BFD7FF" fontSize="11" fontWeight="600">01 DEMAND</text>
          <text x="74" y="66" textAnchor="middle" fill="#FFFFFF" fontSize="12">Poisson Mempool</text>

          <line x1="140" y1="53" x2="164" y2="53" stroke="#7950C7" strokeWidth="2" />
          <rect x="164" y="24" width="140" height="58" rx="4" fill="#213D82" />
          <text x="234" y="48" textAnchor="middle" fill="#BFD7FF" fontSize="11" fontWeight="600">02 SELECTION</text>
          <text x="234" y="66" textAnchor="middle" fill="#FFFFFF" fontSize="12">Stake x max(T, 0.05)</text>

          <line x1="304" y1="53" x2="328" y2="53" stroke="#7950C7" strokeWidth="2" />
          <rect x="328" y="24" width="136" height="58" rx="4" fill="#213D82" />
          <text x="396" y="48" textAnchor="middle" fill="#BFD7FF" fontSize="11" fontWeight="600">03 PROPOSAL</text>
          <text x="396" y="66" textAnchor="middle" fill="#FFFFFF" fontSize="12">Block Build (B=100)</text>

          <line x1="464" y1="53" x2="488" y2="53" stroke="#7950C7" strokeWidth="2" />
          <rect x="488" y="24" width="144" height="58" rx="4" fill="#213D82" />
          <text x="560" y="48" textAnchor="middle" fill="#BFD7FF" fontSize="11" fontWeight="600">04 CONSENSUS</text>
          <text x="560" y="66" textAnchor="middle" fill="#FFFFFF" fontSize="12">2/3 Raw Active Stake</text>

          <line x1="632" y1="53" x2="656" y2="53" stroke="#7950C7" strokeWidth="2" />
          <rect x="656" y="24" width="124" height="58" rx="4" fill="#213D82" />
          <text x="718" y="48" textAnchor="middle" fill="#BFD7FF" fontSize="11" fontWeight="600">05 LEDGER</text>
          <text x="718" y="66" textAnchor="middle" fill="#FFFFFF" fontSize="12">Commit Valid Txs</text>

          <line x1="780" y1="53" x2="804" y2="53" stroke="#7950C7" strokeWidth="2" />
          <rect x="804" y="24" width="108" height="58" rx="4" fill="#7950C7" />
          <text x="858" y="48" textAnchor="middle" fill="#FFFFFF" fontSize="11" fontWeight="600">06 WINDOW</text>
          <text x="858" y="66" textAnchor="middle" fill="#FFFFFF" fontSize="12">HistGB + EWMA</text>

          <path d="M 858 82 L 858 122 L 234 122 L 234 86" fill="none" stroke="#7950C7" strokeWidth="1.8" strokeDasharray="5 4" />
          <text x="546" y="138" textAnchor="middle" fill="#4A5468" fontSize="11.5">
            Strict Causality: Window k updates apply only to slots beginning strictly after window k closes (warm-up: windows 0-11)
          </text>
        </svg>
      </div>

      <div className="grid-2" style={{ marginBottom: 16 }}>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">1. Ledger, Mempool &amp; Six Validity Checks</h2>
          </div>
          <p style={{ marginTop: 0, fontSize: 13.5 }}>
            Each ledger starts with 300 accounts and uses exact integer minor units. Additional manual accounts start at zero and receive genuine transfers.
            Incoming Poisson requests enter a chain-local mempool without executing funds.
            During validation and commit, every transaction undergoes six ordered checks:
          </p>
          <ol style={{ margin: 0, paddingLeft: 18, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
            <li>Signature authorization flag</li>
            <li>Sender account active status</li>
            <li>Exact sequential sender nonce match</li>
            <li>Sufficient balance covering transfer amount plus 10-unit fee</li>
            <li>Receiver account active status</li>
            <li>Daily spending limit check (rollover every 1,000 external requests)</li>
          </ol>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">2. Raw-Stake Consensus &amp; Deadlines</h2>
          </div>
          <p style={{ marginTop: 0, fontSize: 13.5 }}>
            Proposers build blocks of up to 100 transactions once every 12 simulated seconds.
            Honest proposers filter invalid requests; lazy always-YES proposers pack invalid
            transactions; always-NO proposers emit empty blocks; offline proposers miss slots;
            slow proposers delay block broadcast; biased proposers prioritize target accounts and
            skip rival requests.
          </p>
          <p style={{ marginBottom: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
            On-time validator vote bundles arriving before the calibrated slot-relative deadline D
            decide each transaction immediately using integer raw active stake S: accept at the
            first time <span className="formula">3Y ≥ 2S</span>, reject at{" "}
            <span className="formula">3N &gt; S</span>, or leave undecided to retry in the mempool.
            Here Y and N are cumulative on-time YES and NO stake. V2.1 correctly checks the rejection
            threshold even when on-time stake falls below the acceptance quorum.
          </p>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">3. Behavioural Observation &amp; HistGradientBoosting</h2>
          </div>
          <p style={{ marginTop: 0, fontSize: 13.5 }}>
            Every 1,000 voting attempts, nine observable factors are recorded per validator:
            uptime, relative mean and P95 latency, approval rate, acceptance/rejection agreement,
            disagreement rate, and two-step company bias scores (comparing against sufficiently
            observed peers and each validator&apos;s frozen prior baseline).
          </p>
          <p style={{ marginBottom: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
            A 27-feature <span className="mono">HistGradientBoostingClassifier</span> (9 base +
            rolling-3 mean + expanding mean) is trained offline on separate V2 stake-only runs
            using only the 700 training validator IDs targeting operational unreliability (Bad-240),
            using validator-grouped out-of-fold predictions to evaluate calibration. The identity
            method was selected, so the final probabilities have no fitted post-processing calibrator.
            Runtime scoring reads no evaluation or training labels.
          </p>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">4. Trust Smoothing, Floor &amp; Limitations</h2>
          </div>
          <p style={{ marginTop: 0, fontSize: 13.5 }}>
            After the 12-window stake-only warm-up, predicted unreliability converts to{" "}
            <span className="mono">raw_trust = 1 - p_bad</span>, smoothed via EWMA{" "}
            <span className="formula">T_new = 0.70 × T_prev + 0.30 × raw trust</span> and
            floored at <span className="mono">0.05</span>. Both systems share exogenous demand,
            environmental outages/bad days/congestion, and identical per-slot uniform draws u[t].
          </p>
          <p>Trust weights first apply in the next slot. Individual Mode can score using the latest 1,000 attempts after a voted paired settlement.
            Eligible validators need fresh on-time evidence and at least 20 on-time observations in that window. Sparse and pinned rows use canonical trust.
            Sparse probability calibration remains weak under the synthetic link outages studied.
            Eligible proposer weight is raw stake × effective trust in TrustChain and raw stake in
            Traditional PoS. Each weight divided by the sum of eligible weights gives its probability
            in the shared draw. Consensus still uses raw active stake.</p>
          <p style={{ marginBottom: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
            <strong>Key Limitations:</strong> All data is simulated under a simplified network
            model without P2P gossip trees, chain forks, committees, or real cryptography; stake
            and behaviour are independent in the baseline population; consensus safety still depends
            strictly on raw stake (&lt; 1/3 cohesive adversarial stake).
          </p>
        </div>
      </div>
      </DetailSection>
      <section className="panel methodology-metrics">
        <h2 className="panel-title">How to read the results</h2>
        <dl className="metric-list">
          <div><dt>Inclusion delay</dt><dd>Time from arrival to the start of the first inclusion slot.</dd></div>
          <div><dt>Finality</dt><dd>Time from arrival to ledger commit, measured for committed transactions.</dd></div>
          <div><dt>Evaluation populations</dt><dd>Bad-200 is the adversarial proposer cohort. Bad-240 adds operational unreliability for the ML target. Held-out diagnostics shown in Analytics are historical V2.0 results.</dd></div>
        </dl>
      </section>
    </div>
  );
};
