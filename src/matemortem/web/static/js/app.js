import { api } from "./api.js";

const root = document.getElementById("app");
api.get("/api/status").then((s) => {
  root.textContent = `Matemortem ${s.version}`;
});
