import { useState } from "react";
import { Activity, BarChart3, Crosshair, Layers, Play, ShieldCheck, Users } from "lucide-react";
import type { NavSection, PublicConfigInfo } from "../types";
import { BlockMesh } from "../components/BlockMesh";

const sample = [
  { id: "A", stake: 40, trust: .45 },
  { id: "B", stake: 30, trust: .95 },
  { id: "C", stake: 20, trust: .80 },
  { id: "D", stake: 10, trust: .65 },
];
const percent = (value: number) => `${(value * 100).toFixed(1)}%`;

function Draw() {
  const [draw, setDraw] = useState(385);
  const unit = draw / 1000;
  const policies = [
    { name: "Traditional PoS", rule: "Eligible stake", weights: sample.map((row) => row.stake) },
    { name: "TrustChain", rule: "Eligible stake × effective trust", weights: sample.map((row) => row.stake * row.trust) },
  ].map((policy) => {
    const total = policy.weights.reduce((sum, weight) => sum + weight, 0);
    let cumulative = 0;
    const shares = policy.weights.map((weight) => weight / total);
    const winner = shares.findIndex((share) => (cumulative += share) > unit);
    return { ...policy, shares, winner };
  });

  return <section className="draw-card" aria-labelledby="draw-title">
    <div className="draw-intro">
      <span className="draw-icon"><Crosshair size={25} /></span>
      <h2 id="draw-title">The Draw</h2>
      <p>How is the proposer selected?</p>
      <small>Illustrative example with four eligible validators. Both lotteries use the same draw and the same raw stake.</small>
    </div>
    <div className="draw-visual">
      {policies.map((policy) => (
        <div className="draw-policy" key={policy.name}>
          <div className="draw-label"><strong>{policy.name}</strong><span>{policy.rule}</span><b aria-live="polite">Validator {sample[policy.winner].id} selected</b></div>
          <div className="probability-track" aria-label={`${policy.name} selection probabilities`}>
            {policy.shares.map((share, i) => (
              <span key={sample[i].id} className={`probability-segment segment-${i}`} style={{ flex: share }} title={`Validator ${sample[i].id}: ${percent(share)}`}>
                {sample[i].id} <span>{percent(share)}</span>
              </span>
            ))}
            <i className="draw-marker" aria-hidden="true" style={{ left: `${unit * 100}%` }} />
          </div>
          <p className="draw-mobile-shares">{policy.shares.map((share, i) => `${sample[i].id} ${percent(share)}`).join(" · ")}</p>
        </div>
      ))}
      <div className="draw-controls">
        <label htmlFor="shared-draw">Shared draw <output htmlFor="shared-draw">{percent(unit)}</output></label>
        <input id="shared-draw" type="range" min={0} max={999} value={draw} onChange={(event) => setDraw(Number(event.target.value))} />
        <button type="button" className="btn btn-outline btn-sm" onClick={() => setDraw(Math.floor(Math.random() * 1000))}>Draw again</button>
      </div>
    </div>
    <div className="draw-details">
      <table>
        <caption>Illustrative inputs</caption>
        <thead><tr><th scope="col">Validator</th><th scope="col">Stake</th><th scope="col">Trust</th></tr></thead>
        <tbody>{sample.map((row, index) => <tr key={row.id}><th scope="row"><span className={`sample-key segment-${index}`}>{row.id}</span></th><td>{row.stake}</td><td>{row.trust.toFixed(2)}</td></tr>)}</tbody>
      </table>
      <p>Probability = weight ÷ total weight. Consensus voting uses raw active stake.</p>
    </div>
  </section>;
}

interface HomePageProps {
  onNavigate: (page: NavSection) => void;
  config: PublicConfigInfo | null;
}

export function HomePage({ onNavigate, config }: HomePageProps) {
  const detail = [
    { icon: Users, title: "1,000 validators", description: "Diverse simulated behaviours" },
    { icon: Layers, title: "Trust-based lottery", description: "Proposer selection only" },
    { icon: ShieldCheck, title: "Raw-stake voting", description: "Two-thirds acceptance threshold" },
    { icon: Activity, title: `${(config?.slot_duration_ms ?? 12000) / 1000}-second slots`, description: "Paired research simulation" },
  ];
  return <div className="research-home">
    <section className="research-hero">
      <div className="hero-copy">
        <h1>Beyond Stake.<br />Towards <span>Trust.</span></h1>
        <p className="hero-description">TrustChain uses <strong>learned trust to select proposers</strong>. Raw stake determines voting power.</p>
        <div className="hero-actions">
          <button className="btn btn-primary" type="button" onClick={() => onNavigate("simulation")}><Play size={17} /> Explore simulation</button>
          <button className="btn btn-outline" type="button" onClick={() => onNavigate("analytics")}><BarChart3 size={18} /> View results</button>
          <button className="btn btn-outline" type="button" onClick={() => onNavigate("methodology")}>How it works</button>
        </div>
      </div>
      <figure className="mesh-figure">
        <BlockMesh />
        <figcaption>Illustrative network · live results are in Simulation</figcaption>
      </figure>
    </section>
    <div className="research-facts">{detail.map(({ icon: Icon, title, description }) =>
      <div className="research-fact" key={title}><span><Icon size={22} /></span><div><strong>{title}</strong><small>{description}</small></div></div>
    )}</div>
    <Draw />
  </div>;
}
