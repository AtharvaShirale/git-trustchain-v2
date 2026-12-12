# TrustChain V4 public demo deployment

The demo serves simulated payments and research visualizations. Customer selection and administrative transaction controls are public. The demo starts from the preserved synthetic 10,000-round warm-up. The local working ledger and the Neon service are independent of it.

## Render

Use the existing trustchain service with Docker runtime, repository root as the Docker context, Dockerfile at the repository root, and /api/health as the health check. The image uses Python 3.12 and one Gunicorn worker. Render supplies PORT.

Set TRUSTCHAIN_DEMO_ASSET_URL to the HTTPS download URL of the encrypted demo seed released in this GitHub repository. Set TRUSTCHAIN_DEMO_ASSET_KEY in Render's Environment settings from the separately stored key file. Keep the key out of GitHub, Vercel, screenshots and logs. Save environment changes without deploying the old revision when possible. No database connection string is used by V4.

The bootstrap streams and authenticates the encrypted seed before extracting the allowlisted runtime files. On each boot the service creates a writable SQLite ledger if no ledger exists. The default is /app/v4/data/experiment.sqlite3. For an already attached writable disk, EDI_DATABASE can point to a file on that disk. Render Free storage is ephemeral. Expect a reset to the warm-up baseline after spin-down, restart or redeploy, and possible cold starts.

The Git repository and Docker image exclude the raw workbook, SQLite ledger and model. The encrypted release asset contains the required synthetic runtime files and only the five archived training splits referenced by the existing runtime. The test and dev splits and historical research archive are outside the demo bundle.

## Vercel

Use the existing project with frontend as the root, npm run build as the build command, dist as output, and the existing production branch. The frontend uses relative API paths. Vercel proxies /api to the existing Render HTTPS hostname, and Flask's CORS allowlist includes the existing Vercel production origin.

## Cutover

Keep the demo candidate separate from main until Render can access the encrypted seed and the key has been installed. Deploy and verify the candidate backend before promoting the matching frontend to production. Confirm the backend reports its candidate commit and a verified model before running the approved checks on the demo ledger.
