// Zero-context Pi lifecycle hook: prunes uncompressed Pi session JSONL logs older than 30 days.
// Throttled to once every 12 hours on session_shutdown; registers no tools or prompt text.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000;
const THROTTLE_MS = 12 * 60 * 60 * 1000;

function pruneDir(dir, cutoffMs, keepPath) {
	let entries;
	try {
		entries = fs.readdirSync(dir, { withFileTypes: true });
	} catch {
		return;
	}
	for (const entry of entries) {
		const full = path.join(dir, entry.name);
		if (entry.isDirectory()) {
			pruneDir(full, cutoffMs, keepPath);
			try {
				if (fs.readdirSync(full).length === 0) fs.rmdirSync(full);
			} catch {}
			continue;
		}
		if (!entry.isFile() || !entry.name.endsWith(".jsonl")) continue;
		if (keepPath && path.resolve(full) === keepPath) continue;
		try {
			const st = fs.statSync(full);
			if (st.mtimeMs < cutoffMs) fs.unlinkSync(full);
		} catch {}
	}
}

export default function (pi) {
	pi.on("session_shutdown", async (_event, ctx) => {
		try {
			const sessionsDir =
				process.env.PI_CODING_AGENT_SESSION_DIR ||
				path.join(os.homedir(), ".pi", "agent", "sessions");
			if (!fs.existsSync(sessionsDir)) return;

			const stampFile = path.join(sessionsDir, ".last-prune");
			const now = Date.now();
			try {
				const st = fs.statSync(stampFile);
				if (now - st.mtimeMs < THROTTLE_MS) return;
			} catch {}

			fs.writeFileSync(stampFile, `${new Date(now).toISOString()}\n`);
			const current = ctx?.sessionManager?.getSessionFile?.();
			const keepPath = current ? path.resolve(current) : null;
			pruneDir(sessionsDir, now - MAX_AGE_MS, keepPath);
		} catch {}
	});
}
