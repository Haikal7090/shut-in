/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * Base URL of the SHUT-IN API, without a trailing slash (e.g. `https://shutin-api.example.com`).
   * Unset: `http://localhost:8000`. Empty string: same origin (relative URLs, e.g. behind a proxy).
   * Read at build time by Vite; see `src/api/client.ts`.
   */
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
