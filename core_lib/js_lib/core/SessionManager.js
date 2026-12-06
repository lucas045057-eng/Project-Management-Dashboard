const fs = require("fs");
const path = require("path");
const { generateFingerprint } = require("./Fingerprint");

class SessionManager {
  constructor(filename = "session_fingerprints.json") {
    this.dir = path.join(process.cwd(), `${filename.replace(/\.json$/i, "")}_data`);
    if (!fs.existsSync(this.dir)) fs.mkdirSync(this.dir, { recursive: true });
    this.#migrateLegacyFile(path.join(process.cwd(), filename));
  }

  #fileFor(sessionId) {
    const safe = String(sessionId).replace(/[^a-zA-Z0-9_\-]/g, "_");
    return path.join(this.dir, `${safe}.json`);
  }

  #migrateLegacyFile(legacyPath) {
    try {
      if (!fs.existsSync(legacyPath)) return;
      const data = JSON.parse(fs.readFileSync(legacyPath, "utf8"));
      for (const [key, value] of Object.entries(data)) {
        const dest = this.#fileFor(key);
        if (!fs.existsSync(dest)) fs.writeFileSync(dest, JSON.stringify(value, null, 2));
      }
      fs.renameSync(legacyPath, `${legacyPath}.migrated`);
    } catch {
    }
  }

  getOrCreate(sessionId, options = {}) {
    const file = this.#fileFor(sessionId);
    try {
      const fp = JSON.parse(fs.readFileSync(file, "utf8"));
      if (fp && fp.userAgent) return fp;
    } catch {}
    const fingerprint = generateFingerprint(options);
    fs.writeFileSync(file, JSON.stringify(fingerprint, null, 2));
    return fingerprint;
  }

  get(sessionId) {
    try {
      return JSON.parse(fs.readFileSync(this.#fileFor(sessionId), "utf8"));
    } catch {
      return null;
    }
  }

  set(sessionId, fingerprint) {
    fs.writeFileSync(this.#fileFor(sessionId), JSON.stringify(fingerprint, null, 2));
  }

  remove(sessionId) {
    try {
      fs.unlinkSync(this.#fileFor(sessionId));
    } catch {}
  }
}

module.exports = SessionManager;
