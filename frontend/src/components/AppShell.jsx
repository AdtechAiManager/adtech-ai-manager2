import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { LayoutDashboard, Database, Package, ShoppingBag, ScrollText, Store, CircleDot, Plug, LogOut, KeyRound } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ChangePasswordDialog } from "@/components/ChangePasswordDialog";

const NAV = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, testId: "nav-dashboard" },
  { to: "/sources", label: "Fonti CSV", icon: Database, testId: "nav-sources" },
  { to: "/catalog", label: "Catalogo", icon: Package, testId: "nav-catalog" },
  { to: "/listings", label: "Inserzioni eBay", icon: ShoppingBag, testId: "nav-listings" },
  { to: "/logs", label: "Log sync", icon: ScrollText, testId: "nav-logs" },
  { to: "/ebay", label: "Collegamento eBay", icon: Plug, testId: "nav-ebay" },
];

const ModeBadge = ({ live, testId }) => (
  <span data-testid={testId} className={`inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-md border ${
    live ? "bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]" : "bg-[#FEF3C7] text-[#92400E] border-[#FDE68A]"
  }`}>
    <CircleDot className="w-3 h-3" /> {live ? "eBay LIVE" : "eBay MOCK"}
  </span>
);

export default function AppShell() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const activePage = NAV.find((n) => pathname.startsWith(n.to)) || NAV[0];
  const [live, setLive] = useState(false);
  const [pwOpen, setPwOpen] = useState(false);
  const { user, logout } = useAuth();

  useEffect(() => {
    api.get("/ebay/status").then(({ data }) => setLive(data.mode === "live")).catch(() => setLive(false));
  }, [pathname]);

  return (
    <div className="min-h-screen flex bg-[#F9FAFB]">
      {/* Sidebar */}
      <aside className="w-64 shrink-0 border-r border-[#E5E7EB] bg-white hidden md:flex md:flex-col">
        <div className="h-16 flex items-center gap-2 px-6 border-b border-[#E5E7EB]">
          <div className="w-8 h-8 rounded-md bg-[#0053A0] flex items-center justify-center">
            <Store className="w-4 h-4 text-white" />
          </div>
          <div>
            <div className="font-heading font-semibold text-sm tracking-tight">eBay Sync</div>
            <div className="text-[11px] text-[#6B7280] -mt-0.5">CSV → Marketplace</div>
          </div>
        </div>
        <nav className="flex-1 p-3 space-y-1">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              data-testid={item.testId}
              className={({ isActive }) =>
                `flex items-center gap-3 px-3 py-2 rounded-md text-sm transition-colors ${
                  isActive
                    ? "bg-[#EEF2F7] text-[#0053A0] font-semibold"
                    : "text-[#374151] hover:bg-[#F3F4F6]"
                }`
              }
            >
              <item.icon className="w-4 h-4" />
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="p-4 border-t border-[#E5E7EB]">
          <ModeBadge live={live} testId="sidebar-mode-badge" />
          <div className="mt-2 text-[11px] text-[#6B7280] leading-relaxed">
            {live ? "Le pubblicazioni vanno online su eBay.it." : "Pubblicazioni simulate: collega eBay per andare live."}
          </div>
          <div className="mt-4 pt-4 border-t border-[#E5E7EB]">
            <div data-testid="sidebar-user-email" className="text-xs font-semibold text-[#374151] truncate">{user?.email}</div>
            <div className="flex gap-1 mt-2">
              <button data-testid="open-change-password" onClick={() => setPwOpen(true)} className="flex-1 inline-flex items-center justify-center gap-1 text-xs py-1.5 rounded-md hover:bg-[#F3F4F6] transition-colors text-[#374151]">
                <KeyRound className="w-3 h-3" /> Password
              </button>
              <button data-testid="logout-btn" onClick={logout} className="flex-1 inline-flex items-center justify-center gap-1 text-xs py-1.5 rounded-md hover:bg-[#FEF2F2] hover:text-[#B91C1C] transition-colors text-[#374151]">
                <LogOut className="w-3 h-3" /> Esci
              </button>
            </div>
          </div>
          <ChangePasswordDialog open={pwOpen} onOpenChange={setPwOpen} />
        </div>
      </aside>

      {/* Main */}
      <main className="flex-1 flex flex-col min-w-0">
        <header className="h-16 bg-white border-b border-[#E5E7EB] flex items-center justify-between px-3 sm:px-8 sticky top-0 z-30">
          <div className="flex items-center gap-3">
            <Link to="/dashboard" className="md:hidden" aria-label="Dashboard">
              <Store className="w-5 h-5 text-[#0053A0]" />
            </Link>
            <select className="md:hidden max-w-36 rounded border bg-white p-1.5 text-sm" aria-label="Apri pagina del gestionale"
              value={activePage.to} onChange={(event) => navigate(event.target.value)}>
              {NAV.map((item) => <option key={item.to} value={item.to}>{item.label}</option>)}
            </select>
            <div className="hidden md:block">
              <div className="text-[11px] uppercase tracking-[0.2em] text-[#6B7280] font-semibold">Pannello</div>
              <h1 className="font-heading font-semibold text-lg tracking-tight">{activePage.label}</h1>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <ModeBadge live={live} testId="header-mock-badge" />
            <button data-testid="header-logout-btn" onClick={logout} className="md:hidden p-2 rounded-md hover:bg-[#F3F4F6]" aria-label="Esci">
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </header>
        <div className="flex-1 p-6 md:p-8">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
