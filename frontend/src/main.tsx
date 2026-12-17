
  import { createRoot } from "react-dom/client";
  import App from "./app/App.tsx";
  import "./styles/index.css";

  // A tab left open across a deploy still has the OLD build's chunk
  // hashes in memory; the new build's files replace the old ones on the
  // server, so a later dynamic import() of a lazy route/component 404s
  // (or, without the matching nginx fix, gets served index.html instead —
  // "text/html is not a valid JavaScript MIME type"). Vite fires this
  // event for exactly that case; reloading once picks up the new
  // index.html/JS instead of leaving the user stuck on a broken page. The
  // sessionStorage guard stops a reload loop if the failure isn't actually
  // this (e.g. a real network outage).
  window.addEventListener('vite:preloadError', () => {
    const key = 'vite-preload-reload-attempted';
    if (sessionStorage.getItem(key)) return;
    sessionStorage.setItem(key, '1');
    window.location.reload();
  });

  createRoot(document.getElementById("root")!).render(<App />);
