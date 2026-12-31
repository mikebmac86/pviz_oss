// SPDX-License-Identifier: AGPL-3.0-only
// dev/baseline/egress_probe.js - Node twin of egress_probe.py for the frontend
// container (no Python there). Every attempt is EXPECTED TO FAIL.
const dns = require("dns").promises;
const net = require("net");

const NAMES = ["api.pvizgenerator.com", "pvizgenerator.com", "github.com",
  "api.stripe.com", "generativelanguage.googleapis.com", "api.cloudflare.com"];
const IPS = [["1.1.1.1", 443], ["8.8.8.8", 53]];

function tcp(host, port) {
  return new Promise((resolve) => {
    const s = net.connect({ host, port, timeout: 4000 });
    s.on("connect", () => { s.destroy(); resolve({ connected: true }); });
    s.on("timeout", () => { s.destroy(); resolve({ connected: false, error: "timeout" }); });
    s.on("error", (e) => resolve({ connected: false, error: e.code || String(e) }));
  });
}

(async () => {
  const out = { dns: {}, tcp: {} };
  for (const n of NAMES) {
    try { out.dns[n] = { resolved: true, addr: (await dns.lookup(n)).address }; }
    catch (e) { out.dns[n] = { resolved: false, error: e.code || String(e) }; }
  }
  for (const [h, p] of IPS) out.tcp[`${h}:${p}`] = await tcp(h, p);
  const leaks = Object.entries(out.dns).filter(([, v]) => v.resolved).map(([k]) => k)
    .concat(Object.entries(out.tcp).filter(([, v]) => v.connected).map(([k]) => k));
  out.isolated = leaks.length === 0;
  out.leaks = leaks;
  console.log(JSON.stringify(out));
  process.exit(leaks.length === 0 ? 0 : 1);
})();
