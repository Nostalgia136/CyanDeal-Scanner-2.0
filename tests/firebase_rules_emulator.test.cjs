const fs = require("node:fs");
const path = require("node:path");
const {
  initializeTestEnvironment,
  assertSucceeds,
  assertFails,
} = require("../services/device-issuer/node_modules/@firebase/rules-unit-testing");
const { get, ref, set, update } = require("../services/device-issuer/node_modules/firebase/database");

const PROJECT_ID = "demo-cyandeal";
const RULES = fs.readFileSync(
  path.join(__dirname, "..", "firebase.database.rules.json"),
  "utf8"
);

async function seed(env, data) {
  await env.withSecurityRulesDisabled(async (context) => {
    await update(ref(context.database()), data);
  });
}

async function main() {
  const env = await initializeTestEnvironment({
    projectId: PROJECT_ID,
    database: {
      host: process.env.FIREBASE_DATABASE_EMULATOR_HOST?.split(":")[0] || "127.0.0.1",
      port: Number(process.env.FIREBASE_DATABASE_EMULATOR_HOST?.split(":")[1] || 9000),
      rules: RULES,
    },
  });

  try {
    await env.clearDatabase();
    const now = Math.floor(Date.now() / 1000);
    await seed(env, {
      "users/owner/devices/device-a": { role: "preferred", revoked: false },
      "users/owner/devices/device-b": { role: "standby", revoked: false },
      "users/owner/devices/device-revoked": { role: "temporary", revoked: true },
      "users/owner/config/marker": "seed",
    });

    const anonymous = env.unauthenticatedContext();
    const ownerWithoutClaim = env.authenticatedContext("owner");
    const wrongOwner = env.authenticatedContext("someone-else", { device_id: "device-a" });
    const deviceA = env.authenticatedContext("owner", { device_id: "device-a" });
    const deviceB = env.authenticatedContext("owner", { device_id: "device-b" });
    const revoked = env.authenticatedContext("owner", { device_id: "device-revoked" });

    await assertFails(get(ref(anonymous.database(), "users/owner/config")));
    await assertFails(get(ref(ownerWithoutClaim.database(), "users/owner/config")));
    await assertFails(get(ref(wrongOwner.database(), "users/owner/config")));
    await assertSucceeds(get(ref(deviceA.database(), "users/owner/config")));
    await assertSucceeds(set(ref(deviceA.database(), "users/owner/config/probe"), "allowed"));
    await assertFails(get(ref(revoked.database(), "users/owner/config")));
    await assertFails(set(ref(deviceA.database(), "users/owner/devices/device-b/revoked"), true));

    const liveLease = {
      device_id: "device-a",
      lease_id: "lease-a",
      heartbeat_at: now,
      expires_at: now + 90,
    };
    await assertSucceeds(set(ref(deviceA.database(), "users/owner/runtime/active_lease"), liveLease));
    await assertFails(set(ref(deviceB.database(), "users/owner/runtime/active_lease"), {
      device_id: "device-b",
      lease_id: "lease-b",
      heartbeat_at: now,
      expires_at: now + 90,
    }));
    await assertSucceeds(set(ref(deviceA.database(), "users/owner/runtime/active_lease"), {
      ...liveLease,
      heartbeat_at: now + 1,
      expires_at: now + 100,
    }));

    await seed(env, {
      "users/owner/runtime/active_lease": {
        device_id: "device-a",
        lease_id: "expired-lease",
        heartbeat_at: now - 200,
        expires_at: now - 100,
      },
    });
    await assertSucceeds(set(ref(deviceB.database(), "users/owner/runtime/active_lease"), {
      device_id: "device-b",
      lease_id: "takeover-lease",
      heartbeat_at: now,
      expires_at: now + 90,
    }));

    const handoff = {
      request_id: "request-b",
      requested_by: "device-b",
      target_device: "device-a",
      requested_at: now,
      expires_at: now + 60,
    };
    await assertSucceeds(set(ref(deviceB.database(), "users/owner/runtime/handoff_request"), handoff));
    await assertFails(set(ref(deviceA.database(), "users/owner/runtime/handoff_request"), null));
    await assertSucceeds(set(ref(deviceB.database(), "users/owner/runtime/handoff_request"), null));

    await assertSucceeds(set(ref(deviceA.database(), "users/owner/runtime/control"), {
      desired_state: "running",
      generation: 1,
      updated_by_device: "device-a",
    }));
    await assertSucceeds(set(ref(deviceA.database(), "users/owner/runtime/control"), {
      desired_state: "stopped",
      generation: 2,
      updated_by_device: "device-a",
    }));
    await assertFails(set(ref(deviceA.database(), "users/owner/runtime/control"), {
      desired_state: "running",
      generation: 2,
      updated_by_device: "device-a",
    }));

    console.log("PASS: Firebase Realtime Database emulator authorization tests");
  } finally {
    await env.cleanup();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
