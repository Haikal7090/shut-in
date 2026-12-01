#!/usr/bin/env node
/**
 * Generate (or check) the frontend's API contract types from the FastAPI schema.
 *
 *   npm run gen:types     # api/scripts/export_openapi.py -> openapi.json -> src/types/api.d.ts
 *   npm run check:types   # regenerate both into a temp dir; exit 1 if either committed file differs
 *
 * The Pydantic models in core/shutin_core/schemas.py are the single source of truth (tech.md
 * rule 2). Both generated files are committed and must never be edited by hand.
 *
 * Step 2 calls openapi-typescript's Node API with its default options and the CLI's comment
 * header, so the output is byte-identical to `openapi-typescript openapi.json -o src/types/api.d.ts`.
 * Output uses LF line endings on every OS; web/.gitattributes keeps git from converting them.
 * Files whose bytes would not change are not rewritten, so watchers and save hooks do not loop.
 *
 * Python is resolved in this order: $SHUTIN_PYTHON, the repository's .venv
 * (.venv/Scripts/python.exe on Windows, .venv/bin/python elsewhere), then python3 / python on PATH.
 * It needs shutin_core and shutin_api installed (`pip install -e core[ingest] -e api`).
 *
 * Exit codes: 0 written or up to date; 1 --check found a stale or missing file (nothing written);
 * 2 bad arguments, no usable Python, or the API cannot be imported.
 */

import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import openapiTS, { astToString, COMMENT_HEADER } from "openapi-typescript";

const WEB_DIR = resolve(fileURLToPath(new URL("..", import.meta.url)));
const REPO_ROOT = resolve(WEB_DIR, "..");
const EXPORT_SCRIPT = join(REPO_ROOT, "api", "scripts", "export_openapi.py");
const OPENAPI_JSON = join(WEB_DIR, "openapi.json");
const API_TYPES = join(WEB_DIR, "src", "types", "api.d.ts");

const USAGE = "usage: node scripts/gen-types.mjs [--check]";
const INSTALL_HINT =
  "Install the API into that Python with `pip install -e core[ingest] -e api` (from the repository " +
  "root), or point SHUTIN_PYTHON at an interpreter that has it.";

class SetupError extends Error {}

/** Path relative to the repository root, with forward slashes (as export_openapi.py prints). */
function display(path) {
  return relative(REPO_ROOT, path).split(sep).join("/");
}

/** The Python interpreter to run the export script with, or a SetupError. */
function resolvePython() {
  const fromEnv = process.env.SHUTIN_PYTHON?.trim();
  if (fromEnv) return { command: fromEnv, origin: "SHUTIN_PYTHON" };

  const venvPython =
    process.platform === "win32"
      ? join(REPO_ROOT, ".venv", "Scripts", "python.exe")
      : join(REPO_ROOT, ".venv", "bin", "python");
  if (existsSync(venvPython)) return { command: venvPython, origin: "repository .venv" };

  for (const candidate of ["python3", "python"]) {
    // A probe skips the Windows Store "python3" alias, which exists but exits non-zero.
    const probe = spawnSync(candidate, ["--version"], { stdio: "ignore" });
    if (!probe.error && probe.status === 0) return { command: candidate, origin: "PATH" };
  }
  throw new SetupError(
    "no Python found: set SHUTIN_PYTHON, create the repository .venv, or put python3 on PATH. " +
      INSTALL_HINT,
  );
}

/** Run api/scripts/export_openapi.py --out `outPath`. `quiet` hides its output unless it fails. */
function exportOpenapi(python, outPath, { quiet }) {
  const result = spawnSync(python.command, [EXPORT_SCRIPT, "--out", outPath], {
    cwd: REPO_ROOT,
    encoding: "utf8",
    stdio: quiet ? ["ignore", "pipe", "pipe"] : "inherit",
  });
  if (result.error) {
    throw new SetupError(
      `cannot run ${python.command} (from ${python.origin}): ${result.error.message}`,
    );
  }
  if (result.status !== 0) {
    if (quiet) process.stderr.write(`${result.stdout ?? ""}${result.stderr ?? ""}`);
    const hint = result.status === 2 ? ` ${INSTALL_HINT}` : "";
    throw new SetupError(
      `export_openapi.py failed with exit code ${result.status} ` +
        `(Python: ${python.command}, from ${python.origin}).${hint}`,
    );
  }
}

/** The contents of src/types/api.d.ts for the schema at `openapiPath`. */
async function generateTypes(openapiPath) {
  const ast = await openapiTS(pathToFileURL(openapiPath));
  return `${COMMENT_HEADER}${astToString(ast)}`.replace(/\r\n/g, "\n");
}

function readOrNull(path) {
  return existsSync(path) ? readFileSync(path) : null;
}

/** 1-based number of the first line where the two texts differ. */
function firstDifferentLine(expected, actual) {
  const a = expected.split("\n");
  const b = actual.split("\n");
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i += 1) {
    if (a[i] !== b[i]) return i + 1;
  }
  return n;
}

/** Why `path` does not hold `expected` bytes, or null when it does. */
function staleReason(path, expected) {
  const current = readOrNull(path);
  if (current === null) return "is missing";
  if (current.equals(expected)) return null;
  const line = firstDifferentLine(expected.toString("utf8"), current.toString("utf8"));
  return `is out of date (first difference at line ${line})`;
}

async function generate() {
  const python = resolvePython();
  exportOpenapi(python, OPENAPI_JSON, { quiet: false });

  const types = Buffer.from(await generateTypes(OPENAPI_JSON), "utf8");
  const current = readOrNull(API_TYPES);
  if (current?.equals(types)) {
    console.log(`${display(API_TYPES)} is up to date`);
    return 0;
  }
  mkdirSync(dirname(API_TYPES), { recursive: true });
  writeFileSync(API_TYPES, types); // a Buffer, so no newline translation
  console.log(`wrote ${display(API_TYPES)}`);
  return 0;
}

async function check() {
  const python = resolvePython();
  const tmp = mkdtempSync(join(tmpdir(), "shutin-types-"));
  try {
    const freshJson = join(tmp, "openapi.json");
    exportOpenapi(python, freshJson, { quiet: true });
    const expected = [
      [OPENAPI_JSON, readFileSync(freshJson)],
      [API_TYPES, Buffer.from(await generateTypes(freshJson), "utf8")],
    ];

    let stale = 0;
    for (const [path, bytes] of expected) {
      const reason = staleReason(path, bytes);
      if (reason === null) {
        console.log(`${display(path)} is up to date`);
      } else {
        stale += 1;
        console.error(`${display(path)} ${reason}`);
      }
    }
    if (stale > 0) {
      console.error(
        "The generated API contract is stale. Run `npm run gen:types` in web/ and commit " +
          "openapi.json and src/types/api.d.ts.",
      );
      return 1;
    }
    return 0;
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

async function main(argv) {
  const unknown = argv.filter((arg) => arg !== "--check");
  if (unknown.length > 0) {
    console.error(`unknown argument(s): ${unknown.join(" ")}\n${USAGE}`);
    return 2;
  }
  try {
    return argv.includes("--check") ? await check() : await generate();
  } catch (err) {
    if (err instanceof SetupError) {
      console.error(`error: ${err.message}`);
      return 2;
    }
    throw err;
  }
}

process.exitCode = await main(process.argv.slice(2));
