import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { FournisseurLangue } from "./i18n";
import "./styles/maquettes.css";
import "./styles/app.css";
import "./styles/depot.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <FournisseurLangue>
      <App />
    </FournisseurLangue>
  </StrictMode>,
);
