import { lazy, Suspense } from "react";
import { BarChart3, Home, Landmark, Shield } from "lucide-react";
import { HomePage } from "./pages/HomePage";

const CustomerPage = lazy(() => import("./pages/CustomerPage"));
const AdminPage = lazy(() => import("./pages/AdminPage"));

const AnalyticsPage = lazy(() => import("./pages/AnalyticsPage"));

const pages = [
  { path: "/", label: "Home", icon: Home, component: HomePage },
  { path: "/customer", label: "Customer", icon: Landmark, component: CustomerPage },
  { path: "/admin", label: "Admin", icon: Shield, component: AdminPage },
  { path: "/analytics", label: "Analytics", icon: BarChart3, component: AnalyticsPage },
];

export default function App() {
  const current = pages.find(({ path }) => path === (location.pathname.replace(/\/$/, "") || "/"));
  const Page = current?.component;
  return <div className="app-shell site-theme">
    <header className="top-header"><div className="header-inner">
      <a className="brand-mark" href="/">
        <img className="brand-emblem" src="/trustchain-mark.svg" alt="" />
        <span className="brand-title">Trust<span>Chain</span></span>
      </a>
      <nav className="main-nav" aria-label="Main navigation">
        {pages.map(({ path, label, icon: Icon }) =>
          <a key={path} href={path} className={"nav-item" + (current?.path === path ? " active" : "")}
            aria-current={current?.path === path ? "page" : undefined}><Icon size={15} />{label}</a>)}
      </nav>
    </div></header>
    <main className="page-main">
      <Suspense fallback={<p className="container" role="status">Loading page…</p>}>
        {Page ? <Page /> : <div className="container"><h1>Page not found</h1><a href="/">Return to Home</a></div>}
      </Suspense>
    </main>
  </div>;
}
