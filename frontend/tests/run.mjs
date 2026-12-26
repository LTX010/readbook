import { mountReader } from "./dom.mjs";
import * as reader from "./reader.mjs";
import * as progress from "./progress.mjs";
import * as assistant from "./assistant.mjs";

const scenarios = { ...reader, ...progress, ...assistant };
const scenario = process.argv[3] || "agent";
if (!Object.hasOwn(scenarios, scenario)) {
  throw new Error("Unknown reader scenario: " + scenario);
}

try {
  if (scenario === "immersiveMobile") {
    window.matchMedia = () =>
      Object.assign(new window.EventTarget(), { matches: true });
  }
  await mountReader();
  await scenarios[scenario]();
  process.exit(0);
} catch (error) {
  console.error(error);
  process.exit(1);
}
