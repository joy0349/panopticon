import "@blueprintjs/core/lib/css/blueprint.css";
import "@blueprintjs/icons/lib/css/blueprint-icons.css";
import "./styles.css";

import { BlueprintProvider } from "@blueprintjs/core";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import "./theme"; // sets the light or dark class on <body> before the first paint

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BlueprintProvider>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </BlueprintProvider>
  </StrictMode>,
);
