// Device-only preview worker. Import only pinned package sources from the host.
// The submitted diagram is JSON data in a separate realm. No host object crosses over.
import {createContext, SourceTextModule} from "node:vm";

async function start() {
  for (const scope of ["fs.read", "fs.write", "child", "worker"]) {
    if (process.permission.has(scope)) throw Error();
  }
  process.stdin.setEncoding("utf8");
  let input = "";
  for await (const part of process.stdin) input += part;
  const [sources, payload] = JSON.parse(input);
  const context = createContext(Object.create(null), {codeGeneration:{strings:false, wasm:false}});
  context.payload = payload;
  const modules = new Map(Object.entries(sources).map(([name,source]) =>
    ["./" + name, new SourceTextModule(source, {context})]));
  const main = new SourceTextModule(String.raw`
    import {render, sanitizeSvg} from "./visuals.js";
    import {check} from "./check.js";
    import {filmSvgs, sheetSvg} from "./sheet.js";
    import {RECIPES, fromRecipe} from "./recipes.js";
    import "./voice.js";
    if (["process","require","fetch","WebSocket","XMLHttpRequest","Deno","Bun"]
        .some(name => name in globalThis)) throw Error();
    const [op, args] = JSON.parse(payload);
    function preview() {
      if (op === "probe") return "ready";
      if (args.recipe && !Object.hasOwn(RECIPES, args.recipe)) throw Error();
      const spec = args.recipe ? fromRecipe(args.recipe,args.data) : args.spec;
      if (op === "check") {
        const issues = check(spec, args.explanation);
        for (const item of issues) if (item.code === "sanitized") item.level = "error";
        // Avoid exposing raw exceptions, untrusted markup, or arbitrary field names.
        return JSON.stringify(issues.sort((a,b) => Number(b.level==="error") - Number(a.level==="error"))
          .slice(0,32).map(({level,code,path}) => [level,code,path]));
      }
      if (!Array.isArray(spec.components) || spec.components.length>80 ||
          !Array.isArray(spec.steps) || !spec.steps.length || spec.steps.length>12) throw Error();
      for (const c of spec.components)
        if (c.type==="svg" && sanitizeSvg(c.markup)!==c.markup) throw Error();
      if (op === "sheet") return sheetSvg(spec,{params:args.params});
      if (op === "snapshot") return JSON.stringify(filmSvgs(spec,{params:args.params}));
      const step = args.step ?? spec.steps.length-1;
      if (step>=spec.steps.length) throw Error();
      const frame = render(spec,{step,params:args.params});
      if (op === "render") return frame.svg;
      if (op !== "ids") throw Error();
      const elements = frame.elements.map(({id,kind})=>({id,kind,component:id.split(/[.[]/)[0]}));
      return JSON.stringify(args.recipe ? {elements,spec} : {elements});
    }
    export const report = preview();
  `, {context});
  await main.link((name, from) => {
    const child = modules.get(name);
    if (child && (from===main || name==="./visuals.js")) return child;
    throw Error();
  });
  await main.evaluate({timeout:1800});
  const output = main.namespace.report;
  if (typeof output !== "string" || Buffer.byteLength(output)>6*1024*1024) throw Error();
  process.stdout.write(output);
}
start().catch(() => { process.exitCode = 1; });
