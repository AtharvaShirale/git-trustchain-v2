import React from "react";

export const MethodologyPage: React.FC = () => {
  return (
    <div className="container">
      <h1 className="section-heading">Methodology &amp; System Architecture</h1>
      <p className="section-sub">
        How TrustChain models a slot-based Proof-of-Stake banking blockchain, isolates consensus
        voting power from learned proposer reliability, and evaluates paired experiments without
        label leakage.
      </p>

      <div className="panel" style={{ marginBottom: 18 }}>
        <div className="panel-header">
          <h2 className="panel-title">V2 Slot Lifecycle &amp; Causal Boundary</h2>
        </div>
        <svg viewBox="0 0 920 150" style={{ width: "100%", height: "auto", display: "block" }} role="img" aria-label="TrustChain V2 slot pipeline diagram">
          <rect x="8" y="24" width="132" height="58" rx="4" fill="#202B38" />
          <text x="74" y="48" textAnchor="middle" fill="#B69A68" fontSize="11" fontWeight="600">01 DEMAND</text>
          <text x="74" y="66" textAnchor="middle" fill="#F4F0E8" fontSize="12">Poisson Mempool</text>

          <line x1="140" y1="53" x2="164" y2="53" stroke="#876C3D" strokeWidth="2" />
          <rect x="164" y="24" width="140" height="58" rx="4" fill="#202B38" />
          <text x="234" y="48" textAnchor="middle" fill="#B69A68" fontSize="11" fontWeight="600">02 SELECTION</text>
          <text x="234" y="66" textAnchor="middle" fill="#F4F0E8" fontSize="12">Stake x max(T, 0.05)</text>

          <line x1="304" y1="53" x2="328" y2="53" stroke="#876C3D" strokeWidth="2" />
          <rect x="328" y="24" width="136" height="58" rx="4" fill="#202B38" />
          <text x="396" y="48" textAnchor="middle" fill="#B69A68" fontSize="11" fontWeight="600">03 PROPOSAL</text>
          <text x="396" y="66" textAnchor="middle" fill="#F4F0E8" fontSize="12">Block Build (B=100)</text>

          <line x1="464" y1="53" x2="488" y2="53" stroke="#876C3D" strokeWidth="2" />
          <rect x="488" y="24" width="144" height="58" rx="4" fill="#202B38" />
          <text x="560" y="48" textAnchor="middle" fill="#B69A68" fontSize="11" fontWeight="600">04 CONSENSUS</text>
          <text x="560" y="66" textAnchor="middle" fill="#F4F0E8" fontSize="12">2/3 Raw Active Stake</text>

          <line x1="632" y1="53" x2="656" y2="53" stroke="#876C3D" strokeWidth="2" />
          <rect x="656" y="24" width="124" height="58" rx="4" fill="#202B38" />
          <text x="718" y="48" textAnchor="middle" fill="#B69A68" fontSize="11" fontWeight="600">05 LEDGER</text>
          <text x="718" y="66" textAnchor="middle" fill="#F4F0E8" fontSize="12">Commit Valid Txs</text>

          <line x1="780" y1="53" x2="804" y2="53" stroke="#876C3D" strokeWidth="2" />
          <rect x="804" y="24" width="108" height="58" rx="4" fill="#876C3D" />
          <text x="858" y="48" textAnchor="middle" fill="#F4F0E8" fontSize="11" fontWeight="600">06 WINDOW</text>
          <text x="858" y="66" textAnchor="middle" fill="#FAF7F1" fontSize="12">HistGB + EWMA</text>

          <path d="M 858 82 L 858 122 L 234 122 L 234 86" fill="none" stroke="#876C3D" strokeWidth="1.8" strokeDasharray="5 4" />
          <text x="546" y="138" textAnchor="middle" fill="#4B5766" fontSize="11.5">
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
            Each simulation maintains 300 accounts using exact minor-unit integer accounting.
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
            first time <span className="mono">3 * yes &gt;= 2 * S</span>, reject at{" "}
            <span className="mono">3 * no &gt; S</span>, or leave undecided to retry in the mempool.
          </p>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">3. Behavioural Observation &amp; Calibrated HistGB</h2>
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
            and calibrated using validator-grouped out-of-fold predictions. At runtime, no labels
            are read.
          </p>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">4. Trust Smoothing, Floor &amp; Limitations</h2>
          </div>
          <p style={{ marginTop: 0, fontSize: 13.5 }}>
            After the 12-window stake-only warm-up, predicted unreliability converts to{" "}
            <span className="mono">raw_trust = 1 - p_bad</span>, smoothed via EWMA{" "}
            <span className="mono">T_new = (1 - 0.30) * T_prev + 0.30 * raw_trust</span> and
            floored at <span className="mono">0.05</span>. Both systems share exogenous demand,
            environmental outages/bad days/congestion, and identical per-slot uniform draws u[t].
          </p>
          <p style={{ marginBottom: 0, fontSize: 13.5, color: "var(--ink-dark-muted)" }}>
            <strong>Key Limitations:</strong> All data is simulated under a simplified network
            model without P2P gossip trees, chain forks, committees, or real cryptography; stake
            and behaviour are independent in the baseline population; consensus safety still depends
            strictly on raw stake (&lt; 1/3 cohesive adversarial stake).
          </p>
        </div>
      </div>
    </div>
  );
};
