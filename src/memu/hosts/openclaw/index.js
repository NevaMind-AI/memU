// memU managed OpenClaw plugin.
import { spawn } from "node:child_process";

const PYTHON = __MEMU_PYTHON__;
const BASE_DIR = __MEMU_BASE_DIR__;
const SESSION_DIR = __MEMU_SESSION_DIR__;
const NON_PERSON_KEY = /(^|:)(subagent|cron|boot|acp|hook|explicit):|:explicit:model-run-|^hook:/;

function shouldSkip(ctx) {
  if (process.env.MEMU_BRIDGING_RUN === "1") return true;
  const sessionKey = String(ctx?.sessionKey || "");
  return Boolean(sessionKey && NON_PERSON_KEY.test(sessionKey));
}

function resolveAgentId(ctx) {
  const sessionKey = String(ctx?.sessionKey || "");
  const fallback = sessionKey.startsWith("agent:") ? sessionKey.split(":")[1] : "main";
  return String(ctx?.agentId || fallback || "main");
}

function runPromptHook(payload) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (!settled) {
        settled = true;
        resolve(value);
      }
    };
    try {
      const child = spawn(
        PYTHON,
        ["-I", "-m", "memu.hosts.openclaw.cli", "prompt-hook", "--base-dir", BASE_DIR],
        { stdio: ["pipe", "pipe", "ignore"], windowsHide: true, env: process.env },
      );
      const chunks = [];
      const timer = setTimeout(() => {
        try {
          child.kill();
        } catch {}
        finish(undefined);
      }, 42000);
      child.stdout.on("data", (chunk) => chunks.push(chunk));
      child.on("error", () => {
        clearTimeout(timer);
        finish(undefined);
      });
      child.on("close", (code) => {
        clearTimeout(timer);
        if (code !== 0) return finish(undefined);
        try {
          const parsed = JSON.parse(Buffer.concat(chunks).toString("utf8"));
          const ctxText =
            typeof parsed?.prependContext === "string" && parsed.prependContext ? parsed.prependContext : "";
          finish(ctxText ? { prependContext: ctxText } : undefined);
        } catch {
          finish(undefined);
        }
      });
      child.stdin?.end(JSON.stringify(payload));
    } catch {
      finish(undefined);
    }
  });
}

export default {
  id: "memu",
  name: "memU",
  register(api) {
    api.on(
      "before_prompt_build",
      async (event, ctx) => {
        if (shouldSkip(ctx)) return undefined;
        const prompt =
          typeof event?.currentUserMessage === "string"
            ? event.currentUserMessage
            : typeof event?.prompt === "string"
              ? event.prompt
              : "";
        if (!prompt.trim()) return undefined;
        return await runPromptHook({
          hook_event_name: "before_prompt_build",
          prompt,
          agent_id: resolveAgentId(ctx),
          session_key: String(ctx?.sessionKey || ""),
          session_id: String(ctx?.sessionId || ""),
        });
      },
      { timeoutMs: 45000 },
    );

    api.on("agent_end", (_event, ctx) => {
      if (shouldSkip(ctx)) return;
      const payload = {
        hook_event_name: "agent_end",
        agent_id: resolveAgentId(ctx),
        session_key: String(ctx?.sessionKey || ""),
        session_id: String(ctx?.sessionId || ""),
      };
      try {
        const child = spawn(
          PYTHON,
          ["-I", "-m", "memu.hosts.openclaw.cli", "memorize-hook", "--base-dir", BASE_DIR, "--session-dir", SESSION_DIR],
          { detached: true, stdio: ["pipe", "ignore", "ignore"], windowsHide: true, env: process.env },
        );
        child.stdin?.end(JSON.stringify(payload));
        child.unref();
      } catch {}
    });
  },
};
