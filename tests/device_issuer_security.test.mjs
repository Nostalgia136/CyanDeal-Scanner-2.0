import test from "node:test";
import assert from "node:assert/strict";
import {
  deviceSecretHash,
  constantTimeEqual,
  publicDevice,
  config,
} from "../services/device-issuer/src/index.js";

const env = { PAIRING_PEPPER: "a".repeat(64) };
const secret = "S".repeat(43);

test("device proof hash is stable for the same owner, installation and secret", async () => {
  const a = await deviceSecretHash("owner-1", "a".repeat(32), secret, env);
  const b = await deviceSecretHash("owner-1", "a".repeat(32), secret, env);
  assert.equal(a, b);
  assert.match(a, /^[a-f0-9]{64}$/);
});

test("device proof hash is bound to owner, device id and secret", async () => {
  const base = await deviceSecretHash("owner-1", "a".repeat(32), secret, env);
  const wrongSecret = await deviceSecretHash("owner-1", "a".repeat(32), "T".repeat(43), env);
  const wrongDevice = await deviceSecretHash("owner-1", "b".repeat(32), secret, env);
  const wrongOwner = await deviceSecretHash("owner-2", "a".repeat(32), secret, env);
  assert.notEqual(base, wrongSecret);
  assert.notEqual(base, wrongDevice);
  assert.notEqual(base, wrongOwner);
});

test("invalid or missing device proof secrets are rejected", async () => {
  await assert.rejects(() => deviceSecretHash("owner", "a".repeat(32), "short", env));
  await assert.rejects(() => deviceSecretHash("owner", "a".repeat(32), "", env));
});

test("constant-time comparison accepts only identical proof hashes", () => {
  assert.equal(constantTimeEqual("a".repeat(64), "a".repeat(64)), true);
  assert.equal(constantTimeEqual("a".repeat(64), "b".repeat(64)), false);
  assert.equal(constantTimeEqual("short", "longer"), false);
});

test("public device response strips the stored proof hash", () => {
  const result = publicDevice({
    device_id: "a".repeat(32),
    role: "preferred",
    device_secret_hash: "private-hash",
  });
  assert.equal(result.device_id, "a".repeat(32));
  assert.equal(result.role, "preferred");
  assert.equal("device_secret_hash" in result, false);
});

test("issuer configuration requires an explicit HTTPS origin", () => {
  const base = {
    FIREBASE_PROJECT_ID: "demo-project",
    FIREBASE_DATABASE_URL: "https://demo-project-default-rtdb.firebaseio.com",
    FIREBASE_API_KEY: "demo-api-key",
    SERVICE_ACCOUNT_JSON: "{}",
    PAIRING_PEPPER: "p".repeat(64),
  };
  assert.throws(() => config({ ...base }), /ALLOWED_ORIGIN/);
  assert.throws(() => config({ ...base, ALLOWED_ORIGIN: "http://localhost:3000" }), /HTTPS origin/);
  assert.throws(() => config({ ...base, ALLOWED_ORIGIN: "https://example.com/app" }), /without a path/);
  assert.doesNotThrow(() => config({ ...base, ALLOWED_ORIGIN: "https://example.com" }));
});
