import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

const KEY = "test-key-0123456789-abcdefghij";
const FRESH = "http://127.0.0.1:18902";

const manifest = (project: string, scenes: object[]) => JSON.stringify({ project_id: project, scenes });
const line = (id: string, text: string) => ({ id, text, voice_id: "professor_alex" });

// Any console error or failed request to the page itself fails the test.
test.beforeEach(({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
});

async function runBatch(page: Page, body: string) {
  await page.goto("/batch");
  await page.getByLabel("Batch manifest").fill(body);
  await page.getByRole("button", { name: "Generate batch" }).click();
}

test("a new installation can be connected from Settings without exposing the key", async ({ page }) => {
  await page.goto(`${FRESH}/generate`);
  await expect(page.getByText("Add Google credentials to generate audio")).toBeVisible();
  await expect(page.getByRole("button", { name: "Generate audio" })).toBeDisabled();

  const bodies: string[] = [];
  page.on("response", async (r) => {
    if (r.url().includes("/api/")) bodies.push(await r.text().catch(() => ""));
  });
  await page.goto(`${FRESH}/settings`);
  await page.getByLabel("Gemini API key").fill(KEY);
  await page.getByRole("button", { name: "Save key" }).click();
  await expect(page.getByText("Google connected")).toBeVisible();
  await page.getByRole("button", { name: "Test generation" }).click();
  await expect(page.getByText("Google generated a test sentence")).toBeVisible();
  await expect(page.getByText(/Last worked with gemini-3.8-flash-tts/).first()).toBeVisible();
  expect(bodies.join("")).not.toContain(KEY);
  expect(await page.context().cookies()).toMatchObject([{ httpOnly: true, sameSite: "Strict" }]);

  await page.getByRole("button", { name: "Remove key" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Remove key" }).click();
  await expect(page.getByText("Credentials needed")).toBeVisible();
});

test("generate, play, replace and download a line", async ({ page }) => {
  await page.goto("/generate");
  await page.getByLabel("Text to speak").fill("Plants turn light into food.");
  await page.getByRole("button", { name: "Insert short pause" }).click();
  await expect(page.getByLabel("Text to speak")).toHaveValue(/<short pause>/);
  await page.getByLabel("Voice", { exact: true }).selectOption("professor_alex");
  await page.getByLabel("Pace").selectOption("slow");
  await page.getByLabel("File name").fill("plants");

  await page.getByRole("button", { name: /Preview first/ }).click();
  await expect(page.getByText("Preview, not saved to the project")).toBeVisible();
  await page.getByRole("button", { name: "Generate audio" }).click();
  const take = page.getByRole("article", { name: "plants.wav" });
  await expect(take).toBeVisible();

  await take.getByRole("button", { name: "Play plants.wav" }).click();
  await expect(take.locator("svg rect.fill-primary").first()).toBeAttached();
  const [download] = await Promise.all([page.waitForEvent("download"), take.getByRole("button", { name: "Download WAV" }).click()]);
  expect(download.suggestedFilename()).toBe("plants.wav");
  expect(readFileSync(await download.path()).subarray(0, 4).toString()).toBe("RIFF");

  await page.getByRole("button", { name: "Regenerate and replace this take" }).click();
  await expect(page.getByText("Generating.")).toBeVisible();
  await expect(take).toHaveCount(1);
});

test("generate Indonesian; voices for other languages are not offered", async ({ page }) => {
  await page.goto("/generate");
  await page.getByLabel("Language").selectOption("id-ID");
  const voice = page.getByLabel("Voice", { exact: true });
  await expect(voice.locator("option[value=professor_alex]")).toBeDisabled();
  await voice.selectOption("narrator_indonesia");
  await page.getByLabel("Text to speak").fill("Tahukah kamu bagaimana alam semesta terbentuk?");
  await page.getByRole("button", { name: "Generate audio" }).click();
  await expect(page.getByText(/Indonesian · Narrator Indonesia/)).toBeVisible();
});

test("generate a dialogue", async ({ page }) => {
  await page.goto("/generate");
  await page.getByRole("tab", { name: "Dialogue" }).click();
  await page.getByLabel("Voice of line 1").selectOption("google:Kore");
  await page.getByLabel("Text of line 1").fill("Why is the sky blue?");
  await page.getByLabel("Voice of line 2").selectOption("google:Puck");
  await page.getByLabel("Text of line 2").fill("Because air scatters blue light.");
  await page.getByRole("button", { name: "Generate audio" }).click();
  await expect(page.getByText(/Speaker 1: Why is the sky blue\?/)).toBeVisible();
});

test("batch: check, partial failure, retry, selective regeneration", async ({ page }) => {
  const bad = manifest("e2e-batch", [line("one", "First scene."), line("two", "[always-fail] Second scene.")]);
  await page.goto("/batch");
  await page.getByLabel("Batch manifest").fill("{ not json");
  await page.getByRole("button", { name: "Check without generating" }).click();
  await expect(page.getByText("The manifest is not valid JSON")).toBeVisible();

  await page.getByLabel("Batch manifest").fill(bad.replaceAll("professor_alex", "nobody"));
  await page.getByRole("button", { name: "Check without generating" }).click();
  await expect(page.getByText("one: Unknown voice_id 'nobody'.")).toBeVisible();

  await page.getByLabel("Batch manifest").fill(bad);
  await page.getByRole("button", { name: "Check without generating" }).click();
  await expect(page.getByText("Manifest is valid: 2 scenes")).toBeVisible();
  await page.getByRole("button", { name: "Generate batch" }).click();
  await expect(page.getByText("Partly failed")).toBeVisible();
  await expect(page.getByText("This text was rejected by the test server.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Play one" })).toBeVisible();
  await page.getByRole("button", { name: "Retry unfinished scenes" }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await expect(page.getByText("Partly failed")).toBeVisible();

  // Fix the text of the failed scene and run the manifest again: only that scene is generated.
  await page.getByLabel("Batch manifest").fill(bad.replace("[always-fail] ", ""));
  await page.getByRole("button", { name: "Generate batch" }).click();
  await expect(page.getByText("Reused")).toBeVisible();
  await expect(page.getByText("Completed")).toBeVisible();

  await page.getByRole("checkbox", { name: "Select two" }).click();
  await page.getByRole("button", { name: "Regenerate 1 selected" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Regenerate" }).click();
  await expect(page.getByText("1 of 1 scene finished")).toBeVisible();
});

test("stop a running batch and resume it from History", async ({ page }) => {
  await runBatch(page, manifest("e2e-stop", Array.from({ length: 8 }, (_, i) => line(`s${i}`, `Line number ${i}.`))));
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByText("Cancelled").first()).toBeVisible();
  await page.goto("/history");
  await page.getByRole("link", { name: /e2e-stop/ }).first().click();
  await page.getByRole("button", { name: "Retry unfinished scenes" }).click();
  await expect(page.getByText("Completed")).toBeVisible();
});

test("project lifecycle with an imported script", async ({ page }) => {
  await page.goto("/projects");
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByLabel("Name").fill("Ocean Life");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("link", { name: /Ocean Life/ }).click();
  await page.getByLabel("Script file").setInputFiles({ name: "ocean.md", mimeType: "text/markdown", buffer: Buffer.from("# Title\n\nThe sea is deep.\n\nFish live there.") });
  await expect(page.getByText("ocean.md")).toBeVisible();
  await page.getByLabel("Voice for text scripts").selectOption("professor_alex");
  await page.getByRole("button", { name: "Use in batch" }).click();
  await expect(page.getByLabel("Batch manifest")).toHaveValue(/The sea is deep\./);
  await page.getByRole("button", { name: "Generate batch" }).click();
  await expect(page.getByText("Completed")).toBeVisible();

  await page.goto("/projects?id=ocean-life");
  await expect(page.getByRole("article")).toHaveCount(2);
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("dialog").getByLabel("Name").fill("Deep Ocean");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Deep Ocean" })).toBeVisible();
  await page.getByRole("button", { name: "Archive", exact: true }).click();
  await expect(page.getByRole("button", { name: "Restore" })).toBeVisible();

  await page.getByRole("button", { name: "Delete", exact: true }).first().click();
  const confirm = page.getByRole("alertdialog");
  await expect(confirm.getByRole("button", { name: "Delete project" })).toBeDisabled();
  await confirm.getByRole("textbox").fill("ocean-life");
  await confirm.getByRole("button", { name: "Delete project" }).click();
  await expect(page).toHaveURL(/\/projects$/);
  await expect(page.getByText("Deep Ocean")).toHaveCount(0);
});

test("voice profiles: create, preview, favorite, edit, duplicate, delete, design", async ({ page }) => {
  await page.goto("/voices");
  await page.getByRole("button", { name: "New profile" }).click();
  await page.getByLabel("Name").fill("Coach Kim");
  await page.getByLabel("Google voice").selectOption("Puck");
  await page.getByLabel("Tags").fill("sports, kids");
  await page.getByRole("button", { name: "Create profile" }).click();
  const card = page.getByRole("article", { name: "Coach Kim", exact: true });
  await expect(card.getByText("sports")).toBeVisible();
  await card.getByRole("button", { name: "Preview Coach Kim" }).click();
  await expect(card.getByRole("slider")).toBeVisible();
  await card.getByRole("button", { name: "Favorite Coach Kim" }).click();
  await expect(card.getByRole("button", { name: "Favorite Coach Kim" })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "Edit Coach Kim" }).click();
  await page.getByLabel("Character").fill("Energetic sports coach");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(card.getByText("Energetic sports coach")).toBeVisible();
  await card.getByRole("button", { name: "Duplicate Coach Kim" }).click();
  await page.getByRole("button", { name: "Delete Coach Kim (copy)" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete voice" }).click();
  await expect(page.getByRole("article", { name: "Coach Kim (copy)" })).toHaveCount(0);

  await page.getByRole("button", { name: "Design voice" }).click();
  await page.getByLabel("Name").fill("Old Sailor");
  await page.getByLabel("Voice description").fill("A gravelly, kind old sailor telling stories.");
  await page.getByRole("button", { name: "Create voice" }).click();
  await expect(page.getByRole("article", { name: "Old Sailor" }).getByText("designed by you")).toBeVisible();
});

test("library: search, details, rename, MP3 and delete", async ({ page }) => {
  await runBatch(page, manifest("e2e-library", [line("volcano", "Volcanoes shape the land."), line("river", "Rivers carve valleys.")]));
  await expect(page.getByText("Completed")).toBeVisible();
  await page.goto("/library");
  await page.getByLabel("Search audio").fill("Volcanoes shape");
  const row = page.getByRole("article");
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: "Show details" }).click();
  await expect(page.getByText("File matches its metadata")).toBeVisible();
  await expect(page.getByText("pcm_s16le, 24000 Hz, mono")).toBeVisible();
  await page.keyboard.press("Escape");
  await row.getByRole("button", { name: "Rename" }).click();
  await page.getByLabel("File name").fill("magma");
  await page.getByRole("dialog").getByRole("button", { name: "Rename" }).click();
  await expect(page.getByRole("article", { name: "magma.wav" })).toBeVisible();
  const [mp3] = await Promise.all([page.waitForEvent("download"), row.getByRole("button", { name: "Download MP3" }).click()]);
  expect(mp3.suggestedFilename()).toBe("magma.mp3");
  await row.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete audio" }).click();
  await expect(page.getByText("Nothing matches these filters")).toBeVisible();
});

test("settings are saved", async ({ page }) => {
  await page.goto(`${FRESH}/settings`);
  await page.getByLabel("Scenes at the same time").fill("3");
  await page.getByRole("button", { name: "Save defaults" }).click();
  await expect(page.getByText("Defaults saved")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Scenes at the same time")).toHaveValue("3");
  await expect(page.getByLabel("Port")).toBeDisabled(); // this test server gets its port from the environment
});

test("every page fits a phone, and the menu works", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  for (const path of ["/", "/generate", "/batch", "/voices", "/projects", "/library", "/sfx", "/music", "/editor", "/history", "/settings"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
  await page.goto("/");
  await page.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("link", { name: "Voices" }).click();
  await expect(page.getByRole("heading", { name: "Voices" })).toBeVisible();
});

test("settings: the output folder can be changed and restored", async ({ page }) => {
  // The fresh server has no running jobs, which would block the move.
  await page.goto("http://127.0.0.1:18902/settings");
  const field = page.getByLabel("Save everything in");
  const before = await field.inputValue();
  await field.fill("relative/folder");
  await page.getByRole("button", { name: "Save and move files" }).click();
  await expect(page.getByText("must be a full path").first()).toBeVisible();
  await field.fill(`${before}-moved`);
  await page.getByRole("button", { name: "Save and move files" }).click();
  await expect(page.getByText("Output folder changed").first()).toBeVisible();
  await page.reload();
  await expect(field).toHaveValue(`${before}-moved`);
  await page.getByRole("button", { name: "Move back to the default folder" }).click();
  await expect(field).toHaveValue(before);
});

/** Two seconds of a rising tone as a WAV file. */
function toneFile() {
  const rate = 8000;
  const data = Buffer.alloc(rate * 2 * 2);
  for (let i = 0; i < rate * 2; i++) data.writeInt16LE(Math.round(9000 * Math.sin((i * 2 * Math.PI * (200 + i / 80)) / rate)), i * 2);
  const head = Buffer.alloc(44);
  head.write("RIFF", 0);
  head.writeUInt32LE(36 + data.length, 4);
  head.write("WAVEfmt ", 8);
  head.writeUInt32LE(16, 16);
  head.writeUInt16LE(1, 20);
  head.writeUInt16LE(1, 22);
  head.writeUInt32LE(rate, 24);
  head.writeUInt32LE(rate * 2, 28);
  head.writeUInt16LE(2, 32);
  head.writeUInt16LE(16, 34);
  head.write("data", 36);
  head.writeUInt32LE(data.length, 40);
  return Buffer.concat([head, data]);
}

test("sound effects: add, describe, edit into a project, delete", async ({ page }) => {
  await page.goto("/projects");
  await page.getByRole("button", { name: "New project" }).click();
  await page.getByRole("dialog").getByLabel("Name").fill("E2E Edits");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("link", { name: /E2E Edits/ })).toBeVisible();

  await page.goto("/sfx");
  await page.getByLabel("Audio files").setInputFiles([
    { name: "whoosh besar.wav", mimeType: "audio/wav", buffer: toneFile() },
    { name: "notes.wav", mimeType: "audio/wav", buffer: Buffer.from("not audio") },
  ]);
  const row = page.getByRole("article", { name: "whoosh besar.wav" });
  await expect(row).toBeVisible();
  await expect(page.getByText(/notes.wav.*not a readable audio file/).first()).toBeVisible();
  await row.getByRole("button", { name: "Rename or describe" }).click();
  await page.getByLabel("Description").fill("Fast transition");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByLabel("Search sound effects").fill("transition");
  await expect(row).toBeVisible();

  await row.getByRole("link", { name: "Edit audio" }).or(row.getByRole("button", { name: "Edit audio" })).click();
  const start = page.getByRole("textbox", { name: "Start time" });
  const end = page.getByRole("textbox", { name: "End time" });
  await expect(end).toHaveValue("0:02.000");
  // Slider and text field are two views of the same value.
  await page.getByRole("slider", { name: "Start", exact: true }).fill("0.5");
  await expect(start).toHaveValue("0:00.500");
  await end.fill("1.5");
  await end.press("Enter");
  await expect(page.getByRole("slider", { name: "End", exact: true })).toHaveValue("1.5");
  await start.fill("nonsense");
  await start.press("Enter");
  await expect(start).toHaveValue("0:00.500");
  await page.getByLabel("Fade in").fill("0.9");
  await page.getByLabel("Fade out").fill("0.9");
  await expect(page.getByText(/fades are longer/)).toBeVisible();
  await page.getByLabel("Fade in").fill("0.2");
  await page.getByLabel("Fade out").fill("0.3");
  await page.getByRole("spinbutton", { name: "Volume" }).fill("400");
  await expect(page.getByText(/will be distorted/)).toBeVisible();
  await page.getByRole("spinbutton", { name: "Volume" }).fill("50");
  await page.getByRole("button", { name: "Play selection" }).click();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Play selection" })).toBeVisible();
  await page.getByLabel("Project folder").selectOption("e2e-edits");
  await page.getByLabel("File name").fill("whoosh_short");
  await page.getByRole("button", { name: "Save to project" }).click();
  const saved = page.getByRole("article", { name: "whoosh_short.wav" });
  await expect(saved).toBeVisible();
  await expect(saved.getByText(/Edited from sfx:whoosh besar.wav/)).toBeVisible();
  await page.getByRole("button", { name: "Save to project" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Replace" }).click();
  await expect(page.getByText("Saved to E2E Edits").first()).toBeVisible();

  await page.goto("/sfx");
  await row.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete file" }).click();
  await expect(row).toBeHidden();
});
