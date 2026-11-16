import "@/App.css";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { Toaster } from "sonner";
import AppShell from "@/components/AppShell";
import Dashboard from "@/pages/Dashboard";
import Sources from "@/pages/Sources";
import Mapping from "@/pages/Mapping";
import Catalog from "@/pages/Catalog";
import Listings from "@/pages/Listings";
import Logs from "@/pages/Logs";
import EbaySettings from "@/pages/EbaySettings";
import Login from "@/pages/Login";
import { AuthProvider, ProtectedRoute } from "@/lib/auth";

function App() {
  return (
    <div className="App font-body">
      <BrowserRouter>
        <AuthProvider>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route element={<ProtectedRoute><AppShell /></ProtectedRoute>}>
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/sources" element={<Sources />} />
            <Route path="/sources/:id/mapping" element={<Mapping />} />
            <Route path="/catalog" element={<Catalog />} />
            <Route path="/listings" element={<Listings />} />
            <Route path="/logs" element={<Logs />} />
            <Route path="/ebay" element={<EbaySettings />} />
          </Route>
        </Routes>
        </AuthProvider>
      </BrowserRouter>
      <Toaster position="top-right" richColors />
    </div>
  );
}

export default App;
