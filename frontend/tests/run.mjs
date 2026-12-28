import { mountReader } from "./dom.mjs";
import * as reader from "./reader.mjs";
import * as progress from "./progress.mjs";
import * as profile from "./profile.mjs";
import * as assistant from "./assistant.mjs";
import { recovery } from "./recovery.mjs";

const scenarios = {
  ...reader,
  ...progress,
  ...assistant,
  ...profile,
  recovery,
  requeue: () => recovery({ disconnected: true }),
};
const scenario = process.argv[3] || "agent";
if (!Object.hasOwn(scenarios, scenario)) {
  throw new Error("Unknown reader scenario: " + scenario);
}

try {
  if (scenario === "recovery" || scenario === "requeue") {
    // Keep the production polling path, but speed up the test clock.
    const schedule = globalThis.setInterval;
    globalThis.setInterval = (fn, ms, ...args) =>
      schedule(fn, ms === 3500 ? 100 : ms, ...args);
  }
  if (/^profile\d+$/.test(scenario)) {
    window.innerWidth = Number(scenario.slice(7));
    window.matchMedia = (query) =>
      Object.assign(new window.EventTarget(), {
        matches:
          window.innerWidth <= Number(query.match(/max-width: (\d+)px/)?.[1]),
      });
  }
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
