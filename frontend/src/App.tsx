import React, { useCallback, useEffect, useRef, useState } from "react";
import { Activity, BarChart3, BookOpen, Cpu, Home, ListOrdered, Shield } from "lucide-react";
import { api, buildWebSocketUrl } from "./api/client";
import type { HealthInfo, NavSection, PublicConfigInfo, SessionSnapshot, SlotPayload } from "./types";
import { HomePage } from "./pages/HomePage";
import { SimulationPage } from "./pages/SimulationPage";
import { ValidatorsPage } from "./pages/ValidatorsPage";
import { TransactionsPage } from "./pages/TransactionsPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { MethodologyPage } from "./pages/MethodologyPage";

const NAV_ITEMS: Array<{ id: NavSection; label: string; icon: React.ReactNode }> = [
  { id: "home", label: "Home", icon: <Home size={15} /> },
  { id: "simulation", label: "Simulation", icon: <Cpu size={15} /> },
  { id: "validators", label: "Validators", icon: <Shield size={15} /> },
  { id: "transactions", label: "Transactions", icon: <ListOrdered size={15} /> },
  { id: "analytics", label: "Analytics", icon: <BarChart3 size={15} /> },
  { id: "methodology", label: "Methodology", icon: <BookOpen size={15} /> },
];

export const App: React.FC = () => {
  const [section, setSection] = useState<NavSection>("home");
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [config, setConfig] = useState<PublicConfigInfo | null>(null);
  const [snapshot, setSnapshot] = useState<SessionSnapshot | null>(null);
  const [wsConnected, setWsConnected] = useState(false);

  const sessionIdRef = useRef<string | null>(null);

  const refreshSnapshot = useCallback(async () => {
    try {
      const snap = await api.snapshot();
      sessionIdRef.current = snap.session_id;
      setSnapshot(snap);
    } catch {
      // ignore if backend temporarily unreachable
    }
  }, []);

  useEffect(() => {
    const boot = async () => {
      try {
        const [h, c, s] = await Promise.all([api.health(), api.config(), api.snapshot()]);
        setHealth(h);
        setConfig(c);
        sessionIdRef.current = s.session_id;
        setSnapshot(s);
      } catch {
        // handled cleanly via disconnected status
      }
    };
    void boot();
  }, []);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let alive = true;

    const connect = () => {
      if (!alive) return;
      try {
        ws = new WebSocket(buildWebSocketUrl());
      } catch {
        return;
      }

      ws.onopen = () => {
        if (!alive) return;
        setWsConnected(true);
      };

      ws.onclose = () => {
        if (!alive) return;
        setWsConnected(false);
        reconnectTimer = window.setTimeout(connect, 2000);
      };

      ws.onerror = () => {
        setWsConnected(false);
      };

      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === "session_snapshot") {
            sessionIdRef.current = msg.session_id;
            setSnapshot(msg as SessionSnapshot);
            return;
          }

          if (msg.type === "session_initialized" || msg.type === "simulation_reset") {
            sessionIdRef.current = msg.session_id;
            void refreshSnapshot();
            return;
          }

          // Reject stale events from a superseded session
          if (sessionIdRef.current && msg.session_id && msg.session_id !== sessionIdRef.current) {
            return;
          }

          if (msg.type === "warmup_progress") {
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    status: "warmup",
                    current_slot: msg.slot_idx + 1,
                    warmup_progress: {
                      attempts: msg.attempts,
                      target: msg.warmup_target,
                      is_warmup: msg.is_warmup,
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
                    status: prev.status === "paused" ? "paused" : "running",
                    current_slot: slotPayload.slot_idx + 1,
                    latest_slot: {
                      slot_idx: slotPayload.slot_idx,
                      simulated_time_ms: slotPayload.simulated_time_ms,
                      is_warmup: slotPayload.is_warmup,
                      traditional: slotPayload.traditional,
                      trustchain: slotPayload.trustchain,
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

    connect();
    return () => {
      alive = false;
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, [refreshSnapshot]);

  return (
    <div className="app-shell">
      <header className="top-header">
        <div className="header-inner">
          <button type="button" className="brand-mark" onClick={() => setSection("home")}>
            <span className="brand-emblem" aria-hidden="true">
              <Activity size={16} />
            </span>
            <span>
              <span className="brand-title">TrustChain</span>
              <span className="brand-subtitle">Trust-Aware Proposer Selection Research Platform</span>
            </span>
          </button>

          <nav className="main-nav" aria-label="Main navigation">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`nav-item ${section === item.id ? "active" : ""}`}
                onClick={() => setSection(item.id)}
              >
                {item.icon}
                {item.label}
              </button>
            ))}
          </nav>

          <div className="conn-status" title="Backend connection state">
            <span className={`conn-dot ${wsConnected ? "live" : health ? "" : "offline"}`} />
            <span>{wsConnected ? "Backend Live" : health ? "Backend Ready" : "Disconnected"}</span>
          </div>
        </div>
      </header>

      <main className="page-main">
        {section === "home" && <HomePage health={health} config={config} onNavigate={setSection} />}
        {section === "simulation" && (
          <SimulationPage
            snapshot={snapshot}
            config={config}
            wsConnected={wsConnected}
            onRefreshSnapshot={refreshSnapshot}
          />
        )}
        {section === "validators" && <ValidatorsPage />}
        {section === "transactions" && <TransactionsPage />}
        {section === "analytics" && <AnalyticsPage />}
        {section === "methodology" && <MethodologyPage />}
      </main>

      <footer className="site-footer">
        <div className="footer-inner">
          <span>
            TrustChain V2 — ML-Based Trust-Aware Validator Selection for Blockchain Consensus (Simulated Network)
          </span>
          <span className="mono">
            Schema {config?.schema_version ?? "2.0.0"} | Raw-Stake 2/3 Consensus Preserved
          </span>
        </div>
      </footer>
    </div>
  );
};

export default App;
