# Running the TrustChain V4 website locally

This workspace uses the EDI Version 4 Flask application and its SQLite ledger for the website. V2.1 is retained in Git history. Its engine, backend, deployment files and research outputs remain available for historical reproduction. The V4 website does not import them or connect to Neon.

## Start the preview

Use Python 3.12 and install the pinned V4 dependencies in a separate environment.

```powershell
python -m venv .venv-v4
.\.venv-v4\Scripts\python.exe -m pip install -r v4\requirements.txt
.\.venv-v4\Scripts\python.exe v4\server.py
```

For the single-process preview, build the frontend and start Flask on port 5173 instead of starting Flask on its default port:

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
.\scripts\start_v4.ps1
```

Open http://localhost:5173/. For frontend development with hot reload, start Flask on port 8001 with the command above and run npm run dev from frontend. Vite proxies relative API requests to the local Flask service. To test against a disposable SQLite ledger, set EDI_DATABASE to its absolute path before starting Flask.

The model bundle, model fallback, workbook, SQLite ledger and training files are local runtime assets supplied with V4. They are excluded from Git and container build context. Keep them private. The required assets and their locations are listed in v4/README.md.

## Scope and access

Traditional PoS is a comparator. Only TrustChain's trust-weighted decision controls settlement. The Admin transaction drawer shows prior trust and vote weight from the selected recorded ballot. Customer transaction details include only the selected demo account's recorded post-payment balance. Five illustrative examples appear on Home and Admin.

V4's account selection does not create an authenticated session. Customer endpoints accept client-supplied account IDs, and the Admin APIs have no role authorization. The launcher binds to loopback and rejects non-loopback Host headers. Public deployment requires real authentication, per-account ownership enforcement, admin authorization and a reviewed data and runtime deployment configuration. The previous V2.1 deployment configuration remains historical for this preview.
