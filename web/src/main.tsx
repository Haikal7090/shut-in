import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// Self-hosted fonts (no CDN). Inter for UI, JetBrains Mono for numbers, Cinzel for the wordmark only.
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/cinzel/latin-700.css";
import "./index.css";

import App from "./App";

const rootElement = document.getElementById("root");
if (rootElement === null) {
  throw new Error("SHUT-IN: #root element is missing from index.html");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
