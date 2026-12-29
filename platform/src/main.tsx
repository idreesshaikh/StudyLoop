import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App.tsx";
import { AuthProvider } from "./lib/auth.tsx";
import { applyTheme, followSystemTheme, getTheme } from "./lib/theme.ts";
import "./styles/index.css";

// Apply the persisted theme before first paint (system default otherwise).
applyTheme(getTheme());
followSystemTheme();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
