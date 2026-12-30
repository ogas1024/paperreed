import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const generatedPath = path.resolve("src/shared/api/generated/schema.d.ts");
if (!fs.existsSync(generatedPath)) {
  console.error(`Missing generated schema file: ${generatedPath}`);
  process.exit(1);
}

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "paperreed-api-check-"));
const tmpOut = path.join(tmpDir, "schema.d.ts");
try {
  execFileSync(
    process.platform === "win32" ? "npx.cmd" : "npx",
    ["openapi-typescript", "../contracts/openapi.json", "-o", tmpOut],
    { stdio: "pipe" },
  );
  const expected = fs.readFileSync(tmpOut, "utf-8");
  const actual = fs.readFileSync(generatedPath, "utf-8");
  if (expected !== actual) {
    console.error("Frontend OpenAPI types are out of date. Run `pnpm --dir frontend run api:gen`.");
    process.exit(1);
  }
  console.log("OK: frontend OpenAPI types match contracts/openapi.json.");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
