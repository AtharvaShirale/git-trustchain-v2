import React, { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { BarChart3, Cpu, Home, ListOrdered } from "lucide-react";
import { api, buildWebSocketUrl, claimResearchSession, hasOwnerSession, HttpRequestError, releaseResearchSession, setLiveNetwork } from "./api/client";
import type { LiveNetwork } from "./api/client";
import type { HealthInfo, NavSection, PublicConfigInfo, SessionSnapshot, SlotPayload } from "./types";
import { HomePage } from "./pages/HomePage";
const SimulationPage = lazy(() => import("./pages/SimulationPage").then(module => ({ default: module.SimulationPage })));
const ValidatorsPage = lazy(() => import("./pages/ValidatorsPage").then(module => ({ default: module.ValidatorsPage })));
const TransactionsPage = lazy(() => import("./pages/TransactionsPage").then(module => ({ default: module.TransactionsPage })));
const AnalyticsPage = lazy(() => import("./pages/AnalyticsPage").then(module => ({ default: module.AnalyticsPage })));
const MethodologyPage = lazy(() => import("./pages/MethodologyPage").then(module => ({ default: module.MethodologyPage })));

const BankingPage = lazy(() => import("./pages/BankingPage").then(module => ({ default: module.BankingPage })));

const NAV_ITEMS: Array<{ id: NavSection; label: string; icon: React.ReactNode }> = [
  { id: "home", label: "Home", icon: <Home size={15} /> },
  { id: "simulation", label: "Simulation", icon: <Cpu size={15} /> },
  { id: "transactions", label: "Transactions", icon: <ListOrdered size={15} /> },
  { id: "analytics", label: "Results", icon: <BarChart3 size={15} /> },
];

export const App: React.FC = () => {
  const [section, setSection] = useState<NavSection>("home");
  const [network, setNetwork] = useState<LiveNetwork>("research");
  const [activated, setActivated] = useState(false);
  const [access, setAccess] = useState<"waiting" | "ready" | "blocked">("waiting");
  const [accessError, setAccessError] = useState("");
  const [connectAttempt, setConnectAttempt] = useState(0);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [config, setConfig] = useState<PublicConfigInfo | null>(null);
  const [snapshot, setSnapshot] = useState<SessionSnapshot | null>(null);
  const [wsConnected, setWsConnected] = useState(false);


  const showBank = health?.local_banking === true || health?.hosted_banking === true;
  const mainSection = section === "validators" ? "simulation" : section === "banking" ? "transactions" :
    section === "methodology" ? "home" : section;
  const backendReady = health !== null;
  const researchSection = section === "simulation" || section === "transactions" || section === "validators";
  const visibleResearchPage = useRef(researchSection);
  useEffect(() => { visibleResearchPage.current = researchSection; }, [researchSection]);
  const navigate = useCallback((next: NavSection) => {
    setSection(next);
    if (next === "simulation" || next === "validators" || next === "transactions") {
      setActivated(true);
    }
  }, []);
  const switchNetwork = (next: LiveNetwork) => {
    if (next === network) return;
    setLiveNetwork(next);
    setAccess("waiting");
    setAccessError("");
    setSnapshot(null);
    sessionIdRef.current = null;
    sequenceRef.current = -1;
    setNetwork(next);
  };
  const retryConnection = () => {
    setAccess("waiting");
    setAccessError("");
    setConnectAttempt(value => value + 1);
  };
  const endResearch = async (destination: NavSection = "home") => {
    try {
      await releaseResearchSession();
      setActivated(false);
      setSnapshot(null);
      setAccess("waiting");
      setAccessError("");
      sessionIdRef.current = null;
      sequenceRef.current = -1;
      setSection(destination);
    } catch (error) {
      setAccessError(error instanceof Error ? error.message : "Unable to end the research session.");
    }
  };

  const sessionIdRef = useRef<string | null>(null);
  const sequenceRef = useRef(-1);

  const refreshSnapshot = useCallback(async () => {
    const generation = sessionIdRef.current;
    try {
      const snap = await api.snapshot();
      if (generation !== sessionIdRef.current && snap.session_id !== sessionIdRef.current) return;
      if (sessionIdRef.current === snap.session_id && snap.seq < sequenceRef.current) return;
      sessionIdRef.current = snap.session_id;
      sequenceRef.current = snap.seq;
      setSnapshot(snap);
    } catch {
      // ignore if backend temporarily unreachable
    }
  }, []);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [section]);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    let attempts = 0;
    const boot = async () => {
      try {
        const [h, c] = await Promise.all([api.health(), api.config()]);
        if (!cancelled) { setHealth(h); setConfig(c); }
      } catch {
        if (!cancelled && attempts < 5) timer = window.setTimeout(boot, 1000 * 2 ** attempts++);
        else if (!cancelled) setAccessError("The backend is unavailable. Try connecting again.");
      }
    };
    void boot();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [connectAttempt]);

  useEffect(() => {
    if (!activated || !backendReady) return;
    let ws: WebSocket | null = null;
    const heartbeat = window.setInterval(() => {
      if (network === "research" && visibleResearchPage.current && !document.hidden && ws?.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ action: "ping" }));
      }
    }, 45000);
    let reconnectTimer: number | null = null;
    let retryDelay = 2000;
    let failures = 0;
    const block = (message: string) => {
      if (!alive) return;
      setAccess("blocked");
      setAccessError(message);
    };
    const expired = (event: Event) => {
      if ((event as CustomEvent).detail !== network) return;
      block(network === "banking" ? "Banking administrator access expired." : "Research session expired.");
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      alive = false;
      ws?.close();
    };
    window.addEventListener("trustchain-session-expired", expired);
    const queueReconnect = () => {
      if (failures++ >= 5) {
        block("The live connection is unavailable. Reconnect to resume your session.");
        return;
      }
      reconnectTimer = window.setTimeout(connect, retryDelay);
      retryDelay = Math.min(30000, retryDelay * 2);
    };
    let alive = true;

    const connect = async () => {
      if (!alive) return;
      try {
        const token = network === "banking"
          ? sessionStorage.getItem("trustchain-owner")
          : await claimResearchSession();
        if (!alive) return;
        if (!token) {
          block("Sign in as the Banking administrator.");
          return;
        }
        const snap = await api.snapshot();
        if (!alive) return;
        sessionIdRef.current = snap.session_id;
        sequenceRef.current = snap.seq;
        setSnapshot(snap);
        setAccess("ready");
        setAccessError("");
        ws = new WebSocket(buildWebSocketUrl(), ["trustchain", token]);
      } catch (error) {
        if (!alive) return;
        if (error instanceof HttpRequestError) {
          block(error.message);
          return;
        }
        queueReconnect();
        return;
      }

      ws.onopen = () => {
        if (!alive) return;
        retryDelay = 2000;
        failures = 0;
        setWsConnected(true);
      };

      ws.onclose = () => {
        if (!alive) return;
        setWsConnected(false);
        queueReconnect();
      };

      ws.onerror = () => {
        setWsConnected(false);
      };

      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === "session_snapshot") {
            sessionIdRef.current = msg.session_id;
            sequenceRef.current = msg.seq;
            setSnapshot(msg as SessionSnapshot);
            return;
          }

          if (msg.type === "session_initialized" || msg.type === "simulation_reset") {
            sessionIdRef.current = msg.session_id;
            sequenceRef.current = msg.seq;
            void refreshSnapshot();
            return;
          }

          // Reject stale events from a superseded session
          if (sessionIdRef.current && msg.session_id && msg.session_id !== sessionIdRef.current) {
            return;
          }
          if (typeof msg.seq === "number") {
            if (msg.seq <= sequenceRef.current) return;
            if (msg.seq > sequenceRef.current + 1) void refreshSnapshot();
            sequenceRef.current = msg.seq;
          }

          if (msg.type === "warmup_progress") {
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    status: msg.is_warmup ? "warmup" : "running",
                    current_slot: msg.slot_idx + 1,
                    warmup_progress: {
                      attempts: msg.attempts,
                      target: msg.warmup_target,
                      is_warmup: msg.is_warmup,
                      trad_committed: msg.trad_committed,
                      tc_committed: msg.tc_committed,
                    },
                  }
                : prev
            );
          } else if (msg.type === "slot_completed") {
            const slotPayload = msg as SlotPayload & { seq?: number };
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    status: prev.status === "paused" ? "paused" : slotPayload.is_warmup ? "warmup" : "running",
                    current_slot: slotPayload.slot_idx + 1,
                    latest_slot: {
                      slot_idx: slotPayload.slot_idx,
                      simulated_time_ms: slotPayload.simulated_time_ms,
                      is_warmup: slotPayload.is_warmup,
                      traditional: slotPayload.traditional,
                      trustchain: slotPayload.trustchain,
                      traditional_finished: slotPayload.traditional_finished,
                      trustchain_finished: slotPayload.trustchain_finished,
                    },
                    warmup_progress: {
                      ...prev.warmup_progress,
                      is_warmup: slotPayload.is_warmup,
                      attempts: slotPayload.trustchain?.tx_attempts_cumulative ?? prev.warmup_progress.attempts,
                    },
                  }
                : prev
            );
          } else if (msg.type === "simulation_paused") {
            setSnapshot((prev) => (prev ? { ...prev, status: "paused" } : prev));
          } else if (msg.type === "simulation_resumed") {
            setSnapshot((prev) => (prev ? { ...prev, status: "running" } : prev));
          } else if (msg.type === "simulation_completed") {
            setSnapshot((prev) => (prev ? { ...prev, status: "completed" } : prev));
          } else if (msg.type === "error") {
            setSnapshot((prev) =>
              prev ? { ...prev, status: "error", error_message: msg.message ?? "Simulation error" } : prev
            );
          }
        } catch {
          // ignore malformed event
        }
      };
    };

    void connect();
    return () => {
      alive = false;
      window.removeEventListener("trustchain-session-expired", expired);
      window.clearInterval(heartbeat);
      setWsConnected(false);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, [refreshSnapshot, backendReady, activated, network, connectAttempt]);

  return (
    <div className="app-shell site-theme">
      <header className="top-header">
        <div className="header-inner">
          <button type="button" className="brand-mark" onClick={() => navigate("home")}>
            <img className="brand-emblem" src="/trustchain-mark.svg" alt="" />
            <span>
              <span className="brand-title">Trust<span>Chain</span></span>
              <span className="brand-subtitle">Blockchain Research Platform</span>
            </span>
          </button>

          <nav className="main-nav" aria-label="Main navigation">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`nav-item ${mainSection === item.id ? "active" : ""}`}
                aria-current={mainSection === item.id ? "page" : undefined}
                onClick={() => navigate(item.id)}
              >
                {item.icon}
                {item.label}
              </button>
            ))}
          </nav>

          <div className="conn-status" role="status" title="Backend connection state">
            <span className={`conn-dot ${wsConnected ? "live" : health ? "" : "offline"}`} />
            <span>{wsConnected ? "Live" : health ? "Ready" : "Offline"}</span>
          </div>
        </div>
      </header>

      <main className={`page-main page-${section}`}>
        <Suspense fallback={<div className="container"><p role="status">Loading page…</p></div>}>
        {section === "home" && <HomePage config={config} onNavigate={navigate} />}
        {mainSection === "simulation" && <nav className="container section-switcher" aria-label="Simulation views">
          <button type="button" aria-pressed={section === "simulation"} onClick={() => navigate("simulation")}>Live simulation</button>
          <button type="button" aria-pressed={section === "validators"} onClick={() => navigate("validators")}>Validator Explorer</button>
        </nav>}
        {mainSection === "transactions" && showBank && <nav className="container section-switcher" aria-label="Transaction views">
          <button type="button" aria-pressed={section === "transactions" && network === "research"}
            onClick={() => { switchNetwork("research"); navigate("transactions"); }}>Research payments</button>
          <button type="button" aria-pressed={section === "banking" || network === "banking"} onClick={() => navigate("banking")}>Protected Banking</button>
        </nav>}
        {network === "banking" && researchSection && <div className="container network-context">
          <span>Protected Banking network</span>
          <button type="button" className="btn btn-outline btn-sm" onClick={() => switchNetwork("research")}>Return to ordinary research</button>
        </div>}
        {researchSection && access !== "ready" && <div className="container network-context">
          <p role="status">{accessError || (health ? "Opening live simulation…" : "Connecting to the backend…")}</p>
          {(access === "blocked" || !health) && <button type="button" className="btn btn-primary"
            onClick={() => network === "banking" && !hasOwnerSession() ? navigate("banking") : retryConnection()}>
            {network === "banking" && !hasOwnerSession() ? "Open Banking" : "Connect to simulation"}
          </button>}
        </div>}
        {section === "banking" && <>
          {network === "research" && activated && <div className="container network-context">
            <span>End ordinary research if the protected network needs the simulation slot.</span>
            <button type="button" className="btn btn-outline btn-sm" onClick={() => void endResearch("banking")}>End research session</button>
            {accessError && <span role="status">{accessError}</span>}
          </div>}
          <BankingPage hosted={health?.hosted_banking === true} onAdmin={() => {}}
            openResearch={() => { switchNetwork("banking"); navigate("transactions"); retryConnection(); }} />
        </>}
        {section === "simulation" && access === "ready" && (
          <SimulationPage
            snapshot={snapshot}
            config={config}
            wsConnected={wsConnected}
            onRefreshSnapshot={refreshSnapshot}
            onEndResearch={network === "research" ? () => void endResearch() : undefined}
          />
        )}
        {section === "validators" && access === "ready" && <ValidatorsPage key={snapshot?.session_id ?? "ready"} sessionGeneration={snapshot?.session_id} />}
        {section === "transactions" && access === "ready" && <TransactionsPage sessionGeneration={snapshot?.session_id} protectedNetwork={network === "banking"} />}
        {section === "analytics" && <AnalyticsPage />}
        {section === "methodology" && <><div className="container section-switcher"><button type="button" onClick={() => navigate("home")}>Back to Home</button></div><MethodologyPage /></>}
        </Suspense>
      </main>

      <footer className="site-footer">
        <div className="footer-inner">
          <span>TrustChain · Blockchain Research Platform</span>
        </div>
      </footer>
    </div>
  );
};

export default App;
