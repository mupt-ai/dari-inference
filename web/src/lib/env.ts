const raw = import.meta.env.VITE_API_URL;

if (!raw || typeof raw !== "string") {
  throw new Error("VITE_API_URL is not set. Copy .env.example to .env.");
}

export const API_URL = raw.replace(/\/+$/, "");
