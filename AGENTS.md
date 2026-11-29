# TrustChain V2 development instructions

- Make project changes inside this repository. Treat the parent workspace as reference material and preserve its originals. Inspect Git status before editing and preserve existing work.
- Read [PROJECT_STATUS.md](PROJECT_STATUS.md) for deployment and verification status and [the decision register](docs/ARCHITECTURE_AND_DECISIONS.md) for the approved research design.
- Keep trust strictly in proposer selection. Consensus uses exact integer raw active stake with the existing acceptance, rejection, and undecided rules. Preserve transaction validation order, nonce and ledger integrity, and accounting invariants.
- Preserve validator and account populations, behavioural configurations, observation windows, causal features, scoring and calibration, paired inputs, trained artifacts, and completed results. Use the real simulation in user-facing flows. Seek approval before retraining, repeating completed experiments, or making major scientific, architectural, hosting, or design changes.
- Keep the private validator workbook, models, training labels, sealed data, and credentials out of Git, Docker image layers, public responses, and logs. The server may use the private simulation workbook and inference artifact at runtime. Use only public fields and approved aggregate research results in website output.
- Keep hosting strictly free. Maintain the existing GitHub, Vercel, and Render setup. Review the diff before committing or pushing, and verify production behaviour separately from local tests. Keep project status current when deployment or evidence changes.
- Keep the six existing pages research-oriented and in English. Discuss major redesigns or new features before implementation.
