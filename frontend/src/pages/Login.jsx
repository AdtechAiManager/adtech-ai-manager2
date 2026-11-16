import { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Store, Lock } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/lib/auth";
import { formatApiError } from "@/lib/api";

export default function Login() {
  const { user, login } = useAuth();
  const nav = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const dest = location.state?.from || "/dashboard";

  if (user) return <Navigate to={dest} replace />;

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await login(email, password);
      nav(dest, { replace: true });
    } catch (err) {
      setError(formatApiError(err, "Accesso non riuscito"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen grid lg:grid-cols-2 bg-[#F9FAFB]">
      <div className="hidden lg:flex flex-col justify-between bg-[#0053A0] text-white p-12 bg-grain">
        <div className="flex items-center gap-2">
          <div className="w-9 h-9 rounded-md bg-white/15 flex items-center justify-center"><Store className="w-5 h-5" /></div>
          <span className="font-heading font-semibold tracking-tight">eBay Sync</span>
        </div>
        <div>
          <h1 className="font-heading text-4xl xl:text-5xl font-semibold tracking-tight leading-tight">Listini fornitori,<br />inserzioni sempre allineate.</h1>
          <p className="mt-4 text-white/75 max-w-md">Stock e prezzi aggiornati ogni ora dal CSV, pubblicati sul tuo account eBay.it.</p>
        </div>
        <div className="text-xs text-white/60">Area riservata</div>
      </div>
      <div className="flex items-center justify-center p-6 md:p-12">
        <form onSubmit={submit} data-testid="login-form" className="w-full max-w-sm bg-white border border-[#E5E7EB] rounded-xl p-8 space-y-5">
          <div>
            <div className="w-10 h-10 rounded-md bg-[#EEF2F7] flex items-center justify-center mb-4"><Lock className="w-5 h-5 text-[#0053A0]" /></div>
            <h2 className="font-heading text-2xl font-semibold tracking-tight">Accedi</h2>
            <p className="text-sm text-[#6B7280] mt-1">Solo l&apos;amministratore può accedere.</p>
          </div>
          <div>
            <Label htmlFor="email">Email</Label>
            <Input id="email" data-testid="login-email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </div>
          <div>
            <Label htmlFor="password">Password</Label>
            <Input id="password" data-testid="login-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          {error && <div data-testid="login-error" className="text-sm text-[#B91C1C] bg-[#FEF2F2] border border-[#FECACA] rounded-md px-3 py-2">{error}</div>}
          <Button data-testid="login-submit" type="submit" disabled={busy} className="w-full bg-[#0053A0] hover:bg-[#003F7D] text-white">
            {busy ? "Accesso…" : "Accedi"}
          </Button>
        </form>
      </div>
    </div>
  );
}
