# TrustChain final simplification and release verification

## Website and live simulation

Main navigation now contains Home, Simulation, Transactions and Results. Home links to How It Works, Simulation includes Validator Explorer, and Transactions includes protected Banking. Research and Banking still use separate authenticated network contexts and independent ledgers. Original animation assets, theme and chart renderers remain in use. Results preserves the published corrected V2.1 and historical V2.0 artifacts.

Both panels previously showed Waiting because the fast warm-up path sent progress messages without producing any renderer input. The worker now captures and publishes real paired frames at slot zero and every fifth warm-up slot. Full frame delivery resumes after warm-up. The session snapshot retains the latest real frame. The browser distinguishes live warm-up and reconnecting states. Consent is required before opening a new payment lab in place of an active ordinary research run.

Individual Mode is the primary transaction action and preserves existing balances and history when preparing learned trust. Preparation can follow already settled payments. A pending payment must resolve before preparation proceeds. Continuous Mode remains available and switching within the same lab retains its session. Paired receipts lead with outcomes, proposer probabilities, the effective trust used when relevant, timing and post-attempt balances. The page explains why both ledgers can settle the same way. Button-based details keep voting traces, trust analysis, history and scientific provenance available without the previous triangle controls.

## Persistent Banking continuation

The protected generation still limits admissions to 96 manual payments and a 1,200-slot horizon. Continuous service beyond those boundaries is a remaining release blocker. Safe continuation was not implemented. Raising the numbers or resetting the generation would violate recovery and resource requirements. Restore currently checks and replays the entire operation journal, the simulator retains complete transaction maps and duplicate-ID sets, and payment identifiers depend on the count of in-memory payments. Moving old records out of memory today would risk reusing identifiers or changing how replay, account balances and subsequent trust updates reproduce.

A compatible continuation needs a versioned, atomic engine checkpoint and a bounded replay tail, plus a durable payment ID allocator and an archive for receipts and idempotency lookup. The checkpoint must cover the paired slot and exogenous cursors, ledgers and nonces, pending requests, validator world state, observation history and adaptive trust. A transition must prove exact conservation, duplicate handling, recovery after interruption and the next proposer choices before changing live limits. Existing historical Banking data and research results remain available under the current limits.

## Administrator access and private credential rotation

On localhost, open **Transactions → Protected Banking → Administrator**. Use the existing local administrator code, stored in the Windows user environment as `TRUSTCHAIN_LOCAL_BANK_ADMIN` or in the private local launcher file `%LOCALAPPDATA%\Temp\trustchain-local-bank-admin.txt`. The code is separate from Neon credentials. To retrieve it without printing it, run the following in your own PowerShell session, paste into Banking, then clear the clipboard. Clipboard history or sync should be disabled for this operation.

```powershell
$code = [Environment]::GetEnvironmentVariable('TRUSTCHAIN_LOCAL_BANK_ADMIN', 'User')
if (-not $code) {
  $path = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Temp\trustchain-local-bank-admin.txt'
  $code = (Get-Content -LiteralPath $path -Raw).Trim()
}
Set-Clipboard -Value $code
Remove-Variable code
# After signing in:
Set-Clipboard -Value ''
```

Customer codes are issued or rotated in Banking and displayed only at issuance. The administrator can use **Open research controls → Transaction History** to inspect the protected network. A browser session is not a backup of credentials or data.

For Neon credential rotation, first make and verify a private dump using the procedure in [Persistent Banking release](PERSISTENT_BANKING_RELEASE.md). Arrange a maintenance window, suspend Banking, rotate through the approved Neon account, and update the backend-only Windows user variable and approved future hosting secret. Verify TLS and reopen the saved network before resuming payments. Keep credentials out of Vite variables, command arguments and Git. Preserve the prior application and model artifacts for rollback. No existing credential was rotated during verification.

## Focused verification

- Eight focused tests passed across the new warm-up frame regression, ASGI and payment lab. The TypeScript/Vite production build passed. Renderer SHA-256 hashes match the prior recorded hashes.
- Chromium verified four main sections, Home’s How It Works link, genuine warm-up frames, restoration after visiting Validator Explorer, paired settlement, unchanged lab identity across mode switching, the protected Banking entry and both Results versions. Laptop canvas widths matched. Mobile Home fit the viewport. Screenshots and aggregate results are in `outputs/final-simplification`.
- A disposable Chromium session on the main localhost preview verified Start, Pause, Resume, Reset, and exactly one slot per Step Slot. End Research Session released its token, which the backend subsequently refused. [Control check results](../outputs/final-simplification/control-results.json)
- The main [localhost preview](http://localhost:5173/) serves the revised frontend and the backend with the configured model and private Neon settings. Local Banking is available and hosted Banking remains disabled.
- The earlier certificate-verified Neon migration and targeted fault-recovery checks are recorded in [Persistent Banking release](PERSISTENT_BANKING_RELEASE.md). The container verification uses a separate Neon schema.

### Browser evidence

[Home](../outputs/final-simplification/screenshots/01-home.png) · [Simulation during warm-up](../outputs/final-simplification/screenshots/02-simulation-warmup.png) · [Paired payment](../outputs/final-simplification/screenshots/03-paired-payment.png) · [Protected Banking](../outputs/final-simplification/screenshots/04-protected-banking.png) · [Historical Results](../outputs/final-simplification/screenshots/05-historical-results.png) · [Mobile Home](../outputs/final-simplification/screenshots/06-mobile-home.png). [Browser check results](../outputs/final-simplification/browser-results.json)

## Constrained Linux container

Docker Desktop's `desktop-linux` context reached Engine 29.10.1. The `trustchain-backend:release-check` image built successfully and ran as `appuser` on port 8000 with an HTTP health check. The trained model and validator workbook were mounted read-only. The database URL and administrator code were injected only at runtime. Both packaged Results versions loaded. A host-port request reached the health endpoint, while protected Banking requests used container loopback and the normal authentication flow. The configured cap was 512 MiB including swap and 0.1 CPU. Cgroup readings include the short-lived monitoring commands and Banking verification relay.

| Measurement | Observed |
| --- | ---: |
| Initial Docker start to healthy API | 77.77 s |
| Initial memory after health | 137.91 MiB |
| Startup CPU use | 7.78 CPU-seconds over 77.77 s |
| Open and migrate the isolated Neon network | 13.79 s |
| Learned preparation, 12,091 voting attempts | 214.58 s |
| CPU use added from initial health to end of preparation | 14.64 CPU-seconds |
| Memory after preparation | 270.45 MiB |
| Funded customer payment to paired settlement | 5.36 s |
| Peak memory before restart | 317.04 MiB |
| Total CPU use before restart | 23.76 CPU-seconds |
| Graceful stop command | 12.68 s |
| Same-container restart to healthy API | 83.04 s |
| Replacement container start to healthy API | 81.91 s |
| Protected Banking recovery after API readiness | 152.49 s |
| Memory after recovery and pending settlement | 324.70 MiB |
| Highest observed memory across both runs | 344.08 MiB |
| Replacement container CPU use through recovery and checks | 24.90 CPU-seconds |

The same-container restart reached a healthy API. Its replay outlasted the harness's initial 40-second request deadline. A replacement container with the same image, limits and isolated Neon schema completed replay with a longer deadline. The test verified the saved generation, payer balances and nonces, the historical receipt's status and finality on both ledgers, and the same payment ID when the pending request was resubmitted. The pending payment settled on both ledgers using the recovered TrustChain proposer trust version 3. Both ledgers conserved funds. The isolated schema was also queried with certificate and hostname validation enabled. Customer sign-in, account issuance, funding and payment were verified before restart. Post-recovery state was checked through the administrator path. Earlier Neon verification covers customer sign-in after a backend lifecycle and credential rotation.

Both runs stayed below the memory cap. Health became available before protected replay completed, so Banking can take several minutes to reopen at this CPU limit. This measured recovery covers one prepared network and a small payment history. Replay time and memory at the existing generation caps remain unmeasured. Local Linux measurements cannot establish Render latency, availability or startup behaviour. [Container evidence](../outputs/final-simplification/container-verification.json)

## Final deployment checklist

1. Resolve protected Banking continuation before offering Banking as a long-lived public service.
2. Back up the approved Neon schema privately and verify restoration into a separate empty database. Keep the runtime model/workbook and their matching release revision.
3. After explicit approval, set the frontend's `VITE_API_BASE` to the approved HTTPS API origin. The web client derives WSS from that same setting. Set the exact `TRUSTCHAIN_CORS_ORIGINS` allowlist, supply the two protected runtime assets and configure `/api/health` as the platform health probe. Keep `TRUSTCHAIN_DATABASE_URL` and Banking credentials exclusively on the backend. Keep hosted Banking disabled pending approval and continuation work.
4. After explicit approval, release the verified backend and compatible built frontend. Smoke-test actual ingress and transport policy. A local constrained container does not establish hosted performance or availability.
