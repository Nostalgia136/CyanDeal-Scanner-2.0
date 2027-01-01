import { importPKCS8, SignJWT, jwtVerify, createRemoteJWKSet } from "jose";

const FIREBASE_KEYS = createRemoteJWKSet(new URL("https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"));
let serviceKeyPromise;
let accessTokenCache;

function json(data, status = 200, origin = "") {
  return new Response(JSON.stringify(data), { status, headers: {
    "content-type": "application/json; charset=utf-8", "cache-control": "no-store",
    "access-control-allow-origin": origin, "access-control-allow-methods": "POST, GET, OPTIONS",
    "access-control-allow-headers": "content-type", "vary": "Origin"
  }});
}
function config(env) {
  for (const k of ["FIREBASE_PROJECT_ID","FIREBASE_DATABASE_URL","FIREBASE_API_KEY","SERVICE_ACCOUNT_JSON","PAIRING_PEPPER","ALLOWED_ORIGIN"]) {
    if (!env[k]) throw new Error("Missing server configuration: " + k);
  }
  if (new URL(env.FIREBASE_DATABASE_URL).protocol !== "https:") throw new Error("Database URL must use HTTPS.");
  let allowedOrigin;
  try { allowedOrigin = new URL(env.ALLOWED_ORIGIN); } catch { throw new Error("ALLOWED_ORIGIN must be a valid HTTPS origin."); }
  if (allowedOrigin.protocol !== "https:" || allowedOrigin.origin !== env.ALLOWED_ORIGIN || allowedOrigin.pathname !== "/" || allowedOrigin.search || allowedOrigin.hash) {
    throw new Error("ALLOWED_ORIGIN must be an HTTPS origin without a path, query or fragment.");
  }
  if (String(env.PAIRING_PEPPER).length < 32) throw new Error("PAIRING_PEPPER must contain at least 32 characters.");
}
function account(env) {
  const a = JSON.parse(env.SERVICE_ACCOUNT_JSON);
  if (!a.client_email || !a.private_key || !a.private_key_id) throw new Error("Invalid service-account secret.");
  return a;
}
function key(env) {
  if (!serviceKeyPromise) serviceKeyPromise = importPKCS8(account(env).private_key.replace(/\\n/g,"\n"),"RS256");
  return serviceKeyPromise;
}
async function ownerToken(token, env) {
  if (!token) throw new Error("Missing Firebase ID token.");
  const {payload} = await jwtVerify(token,FIREBASE_KEYS,{issuer:"https://securetoken.google.com/"+env.FIREBASE_PROJECT_ID,audience:env.FIREBASE_PROJECT_ID,algorithms:["RS256"]});
  if (!payload.sub || typeof payload.sub !== "string" || payload.sub.length > 128) throw new Error("Invalid Firebase owner identity.");
  return {uid:payload.sub,email:String(payload.email||"")};
}
async function customToken(uid, deviceId, env) {
  const a=account(env), now=Math.floor(Date.now()/1000);
  return new SignJWT({uid,claims:{device_id:deviceId}})
    .setProtectedHeader({alg:"RS256",typ:"JWT",kid:a.private_key_id})
    .setIssuer(a.client_email).setSubject(a.client_email)
    .setAudience("https://identitytoolkit.googleapis.com/google.identity.identitytoolkit.v1.IdentityToolkit")
    .setIssuedAt(now).setExpirationTime(now+300).sign(await key(env));
}
async function exchange(token, env) {
  const url="https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key="+encodeURIComponent(env.FIREBASE_API_KEY);
  const r=await fetch(url,{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({token,returnSecureToken:true})});
  const d=await r.json();
  if(!r.ok||!d.idToken||!d.refreshToken) throw new Error("Firebase custom-token exchange failed.");
  return {uid:d.localId,id_token:d.idToken,refresh_token:d.refreshToken,expires_in:Number(d.expiresIn||3600)};
}
async function adminAccessToken(env) {
  if(accessTokenCache&&accessTokenCache.exp>Date.now()+60000) return accessTokenCache.token;
  const a=account(env), now=Math.floor(Date.now()/1000);
  const assertion=await new SignJWT({scope:"https://www.googleapis.com/auth/firebase.database https://www.googleapis.com/auth/userinfo.email"})
    .setProtectedHeader({alg:"RS256",typ:"JWT",kid:a.private_key_id})
    .setIssuer(a.client_email).setSubject(a.client_email).setAudience("https://oauth2.googleapis.com/token")
    .setIssuedAt(now).setExpirationTime(now+300).sign(await key(env));
  const r=await fetch("https://oauth2.googleapis.com/token",{method:"POST",headers:{"content-type":"application/x-www-form-urlencoded"},body:new URLSearchParams({grant_type:"urn:ietf:params:oauth:grant-type:jwt-bearer",assertion})});
  const d=await r.json(); if(!r.ok||!d.access_token) throw new Error("Firebase Admin authorization failed.");
  accessTokenCache={token:d.access_token,exp:Date.now()+Number(d.expires_in||3600)*1000}; return accessTokenCache.token;
}
async function firebaseAdminRequest(env,path,method="GET",value=undefined) {
  const token=await adminAccessToken(env);
  const base=env.FIREBASE_DATABASE_URL.replace(/\/+$/,"");
  const options={method,headers:{"content-type":"application/json"}};
  if(value!==undefined) options.body=JSON.stringify(value);
  options.headers.authorization="Bearer "+token;
  const r=await fetch(base+"/"+path+".json",options);
  if(!r.ok) throw new Error("Firebase Admin database operation failed.");
  return r.json();
}
async function mirror(env,uid,d) {
  const path="users/"+encodeURIComponent(uid)+"/devices/"+encodeURIComponent(d.device_id);
  await firebaseAdminRequest(env,path,"PUT",{
    label:d.label,role:d.role,revoked:d.revoked_at!==null,enrolled_at:d.created_at,last_seen_at:d.last_seen_at
  });
}
function validDevice(id,label) {
  if(typeof id!=="string"||!/^[a-f0-9]{32}$/i.test(id)) throw new Error("Invalid device identifier.");
  if(typeof label!=="string"||!label.trim()||label.length>80) throw new Error("Device label must be 1–80 characters.");
}
async function findDevice(env,uid,id) {
  return env.DB.prepare("SELECT uid,device_id,label,role,created_at,last_seen_at,revoked_at,device_secret_hash FROM devices WHERE uid=? AND device_id=?").bind(uid,id).first();
}
function publicDevice(d) {
  if(!d) return null;
  const {device_secret_hash, ...safe} = d;
  return safe;
}
async function active(env,uid,id) {
  const d=await findDevice(env,uid,id);
  if(!d||d.revoked_at!==null) throw new Error("Device is not enrolled or has been revoked.");
  return d;
}
function validDeviceSecret(secret) {
  if(typeof secret!=="string"||!/^[A-Za-z0-9_-]{40,64}$/.test(secret)) {
    throw new Error("Missing or invalid device proof secret.");
  }
}
async function deviceSecretHash(uid,id,secret,env) {
  validDeviceSecret(secret);
  const raw=new TextEncoder().encode(env.PAIRING_PEPPER+":device:"+uid+":"+id+":"+secret);
  const digest=await crypto.subtle.digest("SHA-256",raw);
  return [...new Uint8Array(digest)].map(x=>x.toString(16).padStart(2,"0")).join("");
}
function constantTimeEqual(a,b) {
  if(typeof a!=="string"||typeof b!=="string") return false;
  let diff=a.length^b.length;
  const n=Math.max(a.length,b.length);
  for(let i=0;i<n;i++) diff|=(a.charCodeAt(i)||0)^(b.charCodeAt(i)||0);
  return diff===0;
}
async function requireDeviceProof(env,uid,id,secret) {
  const d=await active(env,uid,id);
  const actual=await deviceSecretHash(uid,id,secret,env);
  if(!constantTimeEqual(actual,d.device_secret_hash)) {
    throw new Error("Device proof does not match this enrolled installation.");
  }
  return d;
}
async function issue(env,uid,id) { return exchange(await customToken(uid,id,env),env); }
async function session(env,owner,id,label,deviceSecret) {
  const now=Math.floor(Date.now()/1000),secretHash=await deviceSecretHash(owner.uid,id,deviceSecret,env);
  let d=await findDevice(env,owner.uid,id);
  if(!d) {
    const ins=await env.DB.prepare("INSERT INTO devices(uid,device_id,label,role,created_at,last_seen_at,device_secret_hash,revoked_at) SELECT ?,?,?,'preferred',?,?,?,NULL WHERE NOT EXISTS(SELECT 1 FROM devices WHERE uid=? AND revoked_at IS NULL)")
      .bind(owner.uid,id,label.trim(),now,now,secretHash,owner.uid).run();
    d=await findDevice(env,owner.uid,id);
    if(!d&&!ins.meta?.changes) throw new Error("Account already has a trusted device. Pair this device using a one-time code.");
  }
  if(!d||d.revoked_at!==null) throw new Error("Device has been revoked. Pair a replacement from an active device.");
  if(!constantTimeEqual(secretHash,d.device_secret_hash)) throw new Error("Device proof does not match this enrolled installation.");
  await env.DB.prepare("UPDATE devices SET label=?,last_seen_at=? WHERE uid=? AND device_id=? AND revoked_at IS NULL")
    .bind(label.trim(),now,owner.uid,id).run();
  d=await findDevice(env,owner.uid,id); await mirror(env,owner.uid,d);
  return {...await issue(env,owner.uid,id),device:publicDevice(d)};
}
async function digest(uid,code,env) {
  const bytes=new TextEncoder().encode(env.PAIRING_PEPPER+":"+uid+":"+code);
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  return [...new Uint8Array(hash)].map(x=>x.toString(16).padStart(2,"0")).join("");
}
function code() { return [...crypto.getRandomValues(new Uint8Array(10))].map(x=>x.toString(16).padStart(2,"0")).join("").toUpperCase(); }
async function createPair(env,owner,id,deviceSecret) {
  await requireDeviceProof(env,owner.uid,id,deviceSecret);
  const c=code(),now=Math.floor(Date.now()/1000),h=await digest(owner.uid,c,env);
  await env.DB.prepare("UPDATE pairing_codes SET consumed_at=? WHERE uid=? AND consumed_at IS NULL AND expires_at>?")
    .bind(now,owner.uid,now).run();
  await env.DB.prepare("INSERT INTO pairing_codes(uid,code_hash,created_by_device,created_at,expires_at,consumed_at) VALUES(?,?,?,?,?,NULL)")
    .bind(owner.uid,h,id,now,now+300).run();
  return {pairing_code:c,expires_in:300};
}
async function redeem(env,owner,id,label,c,deviceSecret) {
  validDevice(id,label);
  const secretHash=await deviceSecretHash(owner.uid,id,deviceSecret,env);
  const now=Math.floor(Date.now()/1000);
  await env.DB.prepare(`INSERT INTO pairing_attempts(uid,window_started_at,attempts) VALUES(?,?,1)
    ON CONFLICT(uid) DO UPDATE SET
    attempts=CASE WHEN pairing_attempts.window_started_at<=? THEN 1 ELSE pairing_attempts.attempts+1 END,
    window_started_at=CASE WHEN pairing_attempts.window_started_at<=? THEN excluded.window_started_at ELSE pairing_attempts.window_started_at END`)
    .bind(owner.uid,now,now-300,now-300).run();
  const attempts=await env.DB.prepare("SELECT attempts FROM pairing_attempts WHERE uid=?").bind(owner.uid).first();
  if(Number(attempts?.attempts||0)>10) throw new Error("Too many pairing attempts. Wait five minutes and try again.");
  if(typeof c!=="string"||!/^[A-F0-9]{20}$/.test(c)) throw new Error("Pairing code is invalid or expired.");
  if(await findDevice(env,owner.uid,id)) throw new Error("Device is already registered or revoked.");
  const h=await digest(owner.uid,c,env);
  const codeRow=await env.DB.prepare("SELECT created_by_device FROM pairing_codes WHERE uid=? AND code_hash=? AND consumed_at IS NULL AND expires_at>?")
    .bind(owner.uid,h,now).first();
  if(!codeRow) throw new Error("Pairing code is invalid, expired, or already used.");
  await active(env,owner.uid,codeRow.created_by_device);
  const roles=await env.DB.prepare("SELECT role FROM devices WHERE uid=? AND revoked_at IS NULL").bind(owner.uid).all();
  const activeRoles=new Set((roles.results||[]).map(row=>row.role));
  const role=["preferred","standby","temporary"].find(candidate=>!activeRoles.has(candidate));
  if(!role) throw new Error("Account already has the maximum of three active devices.");
  // Claim the code and insert the device in one D1 batch. The INSERT only
  // succeeds while the code is still valid and unused; the UPDATE only marks
  // it consumed after this device row exists. D1 batch is transactional, so a
  // unique-role collision rolls back the claim instead of burning the code.
  const results=await env.DB.batch([
    env.DB.prepare("INSERT INTO devices(uid,device_id,label,role,created_at,last_seen_at,device_secret_hash,revoked_at) SELECT ?,?,?,?,?,?,?,NULL WHERE EXISTS (SELECT 1 FROM pairing_codes WHERE uid=? AND code_hash=? AND consumed_at IS NULL AND expires_at>?)")
      .bind(owner.uid,id,label.trim(),role,now,now,secretHash,owner.uid,h,now),
    env.DB.prepare("UPDATE pairing_codes SET consumed_at=? WHERE uid=? AND code_hash=? AND consumed_at IS NULL AND expires_at>? AND EXISTS (SELECT 1 FROM devices WHERE uid=? AND device_id=? AND revoked_at IS NULL)")
      .bind(now,owner.uid,h,now,owner.uid,id),
  ]);
  if(!results?.[0]?.meta?.changes) throw new Error("Pairing code is invalid, expired, or already used.");
  const d=await findDevice(env,owner.uid,id); await mirror(env,owner.uid,d);
  return {...await issue(env,owner.uid,id),device:publicDevice(d)};
}
async function revoke(env,owner,requester,target,deviceSecret) {
  await requireDeviceProof(env,owner.uid,requester,deviceSecret);
  if(typeof target!=="string"||!/^[a-f0-9]{32}$/i.test(target)||target===requester) throw new Error("Select another valid device.");
  const d=await findDevice(env,owner.uid,target);
  if(!d) throw new Error("Device not found.");
  const now=Math.floor(Date.now()/1000);
  if(d.revoked_at===null) {
    const lease=await firebaseAdminRequest(env,"users/"+encodeURIComponent(owner.uid)+"/runtime/active_lease");
    if(lease&&lease.device_id===target&&Number(lease.expires_at||0)>now) {
      throw new Error("Device currently owns the scanner lease. Stop or hand off scanning before revoking it.");
    }
    await env.DB.prepare("UPDATE devices SET revoked_at=? WHERE uid=? AND device_id=? AND revoked_at IS NULL").bind(now,owner.uid,target).run();
    await env.DB.prepare("UPDATE pairing_codes SET consumed_at=? WHERE uid=? AND created_by_device=? AND consumed_at IS NULL")
      .bind(now,owner.uid,target).run();
  }
  // If the preferred device was removed, promote the oldest remaining active device.
  const preferred=await env.DB.prepare("SELECT device_id FROM devices WHERE uid=? AND role='preferred' AND revoked_at IS NULL LIMIT 1")
    .bind(owner.uid).first();
  if(!preferred) {
    const next=await env.DB.prepare("SELECT device_id FROM devices WHERE uid=? AND revoked_at IS NULL ORDER BY created_at LIMIT 1")
      .bind(owner.uid).first();
    if(next) {
      await env.DB.prepare("UPDATE devices SET role='preferred' WHERE uid=? AND device_id=? AND revoked_at IS NULL")
        .bind(owner.uid,next.device_id).run();
      await mirror(env,owner.uid,await findDevice(env,owner.uid,next.device_id));
    }
  }
  // Retry the privileged RTDB mirror even when the D1 revocation was already committed.
  await mirror(env,owner.uid,await findDevice(env,owner.uid,target)); return {revoked:true,device_id:target};
}
async function devices(env,owner,requester,deviceSecret) {
  await requireDeviceProof(env,owner.uid,requester,deviceSecret);
  const r=await env.DB.prepare("SELECT device_id,label,role,created_at,last_seen_at,revoked_at FROM devices WHERE uid=? ORDER BY created_at").bind(owner.uid).all();
  return {devices:(r.results||[]).map(d=>({...d,revoked:d.revoked_at!==null}))};
}
async function readJsonBody(req) {
  const raw=await req.text();
  if(raw.length>16384) throw new Error("Request body is too large.");
  try {
    const data=raw?JSON.parse(raw):{};
    if(!data||typeof data!=="object"||Array.isArray(data)) throw new Error("Invalid JSON request.");
    return data;
  } catch {
    throw new Error("Invalid JSON request.");
  }
}
async function route(req,env) {
  config(env); const u=new URL(req.url),b=req.method==="GET"?{}:await readJsonBody(req);
  if(u.pathname==="/health") return {ok:true};
  if(u.pathname==="/v1/session") {
    const o=await ownerToken(b.id_token,env); validDevice(b.device_id,b.label); return session(env,o,b.device_id,b.label,b.device_secret);
  }
  const o=await ownerToken(b.id_token,env),id=b.device_id;
  if(u.pathname==="/v1/pairing/create") return createPair(env,o,id,b.device_secret);
  if(u.pathname==="/v1/pairing/redeem") return redeem(env,o,id,b.label,b.pairing_code,b.device_secret);
  if(u.pathname==="/v1/devices") return devices(env,o,id,b.device_secret);
  if(u.pathname==="/v1/devices/revoke") return revoke(env,o,id,b.target_device_id,b.device_secret);
  return new Response("Not found",{status:404});
}
export default {async fetch(req,env) {
  const origin=req.headers.get("Origin")||"";
  try {
    // Validate configuration before handling preflight too; otherwise an unset
    // ALLOWED_ORIGIN would leave OPTIONS outside the origin allowlist.
    config(env);
    if(origin&&origin!==env.ALLOWED_ORIGIN) return json({error:"Origin not allowed."},403,env.ALLOWED_ORIGIN);
    if(req.method==="OPTIONS") return new Response(null,{status:204,headers:{
      "access-control-allow-origin":env.ALLOWED_ORIGIN,"access-control-allow-methods":"POST, GET, OPTIONS",
      "access-control-allow-headers":"content-type","access-control-max-age":"86400","vary":"Origin"
    }});
    if(!["GET","POST"].includes(req.method)) return json({error:"Method not allowed."},405,env.ALLOWED_ORIGIN);
    const result=await route(req,env); return result instanceof Response?result:json(result,200,env.ALLOWED_ORIGIN);
  } catch(e) {
    const msg=String(e?.message||"Request failed.");
    const status=/invalid|revoked|already|expired|not enrolled|trusted device|pair this device|origin not allowed/i.test(msg)?403:400;
    return json({error:msg},status,env.ALLOWED_ORIGIN||"");
  }
}};

export { config, deviceSecretHash, constantTimeEqual, publicDevice };
