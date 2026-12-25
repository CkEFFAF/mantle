// Node entry point. The Python host supplies the two trusted package sources and a
// separate JSON string. Never interpolate a submitted value into executable text.
import { SourceTextModule, createContext } from "node:vm";

async function run() {
  for (const scope of ["fs.read", "fs.write", "child", "worker"]) {
    if (process.permission.has(scope)) throw Error();
  }
  let input = "";
  process.stdin.setEncoding("utf8");
  for await (const chunk of process.stdin) input += chunk;
  const [renderer, checker, payload, frames] = JSON.parse(input);
  const context = createContext(Object.create(null), {codeGeneration: {strings: false, wasm: false}});
  // Only a primitive crosses into the realm. No host functions, loader or objects.
  context.payload = payload;
  const visuals = new SourceTextModule(renderer, {context});
  const checks = new SourceTextModule(checker, {context});
  // For the public page: one still picture per step, of specs that were checked when they were saved.
  const stills = String.raw`
    import {render} from "./visuals.js";
    export const report = JSON.stringify(JSON.parse(payload).map(spec => {
      try { return spec.steps.map((_, step) => render(spec, {step, skin: "studio", reduced: true}).svg); }
      catch { return []; }
    }));
  `;
  const main = new SourceTextModule(frames ? stills : String.raw`
    import {check} from "./check.js";
    import {render} from "./visuals.js";
    if (["process", "require", "fetch", "WebSocket", "XMLHttpRequest", "Deno", "Bun"]
        .some(name => name in globalThis)) throw Error();
    const [spec, explanation] = JSON.parse(payload);
    let issues;
    try {
      issues = check(spec, explanation);
    } catch {
      issues = [{level:"error", code:"render", path:"spec"}];
    }
    // Never return interpolated messages, arbitrary object keys, raw SVG or exception data.
    for (const issue of issues) if (issue.code === "sanitized") issue.level = "error";
    const path = /^(?:(?:components|steps|params|cues|show|hi|o|x|dim|hide|grow|path|answer)\[\d+\]|spec|components|params|steps|ask|story|explanation)(?:\.(?:id|type|at|role|src|name|markup|q|prompt|legend|steps|options|what|myths|remember|quiz|ask|answer|word|explain|narrate|from|to|text|camera|say|(?:show|hi|o|x|dim|hide|grow|path|cues|answer|send|move|morph)(?:\[\d+\])?))*$/;
    // What steps may point to, so a wrong reference can be put right. Plain ids only.
    let ids = [];
    try {
      const plain = /^[\p{L}\p{N}_.\[\] -]{1,60}$/u;
      ids = render(spec, {step: 0}).ids.filter(id => plain.test(id));
      if (ids.length > 120) ids = ids.filter((id, i) => i < 100 || i >= ids.length - 20);
    } catch {}
    export const report = JSON.stringify([
      issues.sort((a,b) => Number(b.level === "error") - Number(a.level === "error"))
        .slice(0, 32).map(({level,code,path:p}) => [
          level, code, p.length <= 80 && path.test(p) ? p : ids.includes(p) ? p : "spec"
        ]),
      ids
    ]);
  `, {context});
  await main.link((name, from) => {
    if (from === main && name === "./check.js") return checks;
    if ((from === checks || from === main) && name === "./visuals.js") return visuals;
    throw Error();
  });
  await main.evaluate({timeout: 1800});
  process.stdout.write(main.namespace.report);
}
run().catch(() => { process.exitCode = 1; });