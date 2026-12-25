// Checks WCAG AA contrast (4.5:1) for every text/background token pair in app/globals.css,
// in light and dark mode. Run: node scripts/check_contrast.mjs (exit code 1 on failure).
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
// Tokens are layered: semantic values point at primitives with var(--name), resolved here.
const decls = (sel) => {
  const m = css.match(new RegExp(`(?:^|\\n)${sel}\\s*\\{([\\s\\S]*?)\\n\\}`));
  return Object.fromEntries([...m[1].matchAll(/--([\w-]+):\s*([^;]+);/g)].map((x) => [x[1], x[2].trim()]));
};
const root = decls(":root");
const block = (sel) => {
  const own = sel === ":root" ? root : { ...root, ...decls(sel) };
  const resolve = (v, depth = 0) => {
    const ref = v.match(/^var\(--([\w-]+)\)$/);
    return ref && depth < 5 ? resolve(own[ref[1]] ?? "", depth + 1) : v;
  };
  return Object.fromEntries(
    Object.entries(own)
      .map(([k, v]) => [k, resolve(v)])
      .filter(([, v]) => /^#[0-9a-f]{6}$/i.test(v)),
  );
};
const lum = (hex) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const l = c.map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * l[0] + 0.7152 * l[1] + 0.0722 * l[2];
};
const ratio = (a, b) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};
const PAIRS = [
  ["foreground", "background"],
  ["card-foreground", "card"],
  ["muted-foreground", "card"],
  ["muted-foreground", "background"],
  ["muted-foreground", "muted"],
  ["foreground", "muted"],
  ["primary", "card"],
  ["primary", "background"],
  ["primary-foreground", "primary"],
  ["primary-foreground", "primary-hover"],
  ["primary-soft-foreground", "primary-soft"],
  ["danger-foreground", "danger"],
  ["success", "card"],
  ["warning", "card"],
  ["danger", "card"],
  ["info", "card"],
  ["success-soft-foreground", "success-soft"],
  ["warning-soft-foreground", "warning-soft"],
  ["danger-soft-foreground", "danger-soft"],
  ["info-soft-foreground", "info-soft"],
];
const light = block(":root");
const dark = { ...light, ...block("\\.dark") };
let fail = 0;
for (const [mode, t] of [
  ["light", light],
  ["dark", dark],
]) {
  for (const [fg, bg] of PAIRS) {
    const r = ratio(t[fg], t[bg]);
    const ok = r >= 4.5;
    if (!ok) fail++;
    console.log(`${ok ? "ok  " : "FAIL"} ${mode.padEnd(5)} ${fg} on ${bg}: ${r.toFixed(2)}`);
  }
}
process.exit(fail ? 1 : 0);
