import { Landmark, Scale, ShieldCheck, Users } from "lucide-react";
import { BlockMesh } from "../components/BlockMesh";
import { Examples } from "../components/BankingShared";

const facts = [
  { icon: Users, title: "1,000 validators", description: "Shared ballots for both systems" },
  { icon: Scale, title: "Traditional PoS", description: "Raw-stake vote weighting" },
  { icon: ShieldCheck, title: "TrustChain", description: "Stake × prior trust" },
  { icon: Landmark, title: "Settlement", description: "TrustChain decides the transfer" },
];

export function HomePage() {
  return <div className="research-home">
    <section className="research-hero">
      <div className="hero-copy">
        <h1>Beyond Stake.<br />Towards <span>Trust.</span></h1>
        <p className="hero-description">Compare raw-stake and <strong>trust-weighted voting</strong> on the same simulated payments.</p>
        <div className="hero-actions">
          <a className="btn btn-primary" href="/customer"><Landmark size={17} /> Customer portal</a>
        </div>
      </div>
      <figure className="mesh-figure"><BlockMesh /></figure>
    </section>
    <div className="research-facts">{facts.map(({ icon: Icon, title, description }) =>
      <div className="research-fact" key={title}><span><Icon size={22} /></span><div><strong>{title}</strong><small>{description}</small></div></div>
    )}</div>
    <Examples />
  </div>;
}
