import { expect, test } from "@playwright/test";
import path from "node:path";

// Regenerates the README images with demo data:
//   SCREENSHOTS=1 npx playwright test screenshots
const OUT = path.resolve(__dirname, "../../docs/images");
const voice = "professor_alex";
const scenes = [
  { id: "01_intro", voice_id: voice, text: "Welcome to our science lesson! Today we follow a single ray of sunlight into a leaf." },
  { id: "02_leaf", voice_id: voice, text: "Inside every leaf are tiny green factories called chloroplasts, and they never stop working while the sun is up." },
  { id: "03_pembuka", voice_id: "narrator_indonesia", language: "id-ID", text: "Tahukah kamu bagaimana tumbuhan membuat makanannya sendiri?" },
  { id: "04_penutup", voice_id: "narrator_indonesia", language: "id-ID", text: "Sampai jumpa di pelajaran berikutnya!" },
];

test("README screenshots", async ({ page }) => {
  test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 to regenerate them");
  await page.setViewportSize({ width: 1280, height: 860 });
  const shot = async (name: string) => {
    await page.waitForTimeout(900); // waveforms are decoded after the page has loaded
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  };
  await page.goto("/batch");
  await page.getByLabel("Batch manifest").fill(JSON.stringify({ project_id: "photosynthesis", scenes }, null, 2));
  await page.getByRole("button", { name: "Generate batch" }).click();
  await expect(page.getByText("Completed")).toBeVisible();
  await shot("batch");

  await page.goto("/generate");
  await page.getByLabel("Text to speak").fill("Plants do something remarkable. <short pause> They turn sunlight, water and air into food.");
  await page.getByLabel("Voice", { exact: true }).selectOption(voice);
  await page.getByLabel("Style").fill("Warm, curious, documentary narration");
  await page.getByLabel("Project").selectOption("photosynthesis");
  await page.getByLabel("File name").fill("05_recap");
  await page.getByRole("button", { name: "Generate audio" }).click();
  await expect(page.getByRole("article", { name: "05_recap.wav" })).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot("generate");

  const clips = await (await page.request.get("/api/v1/audio?project_id=photosynthesis")).json();
  const file = async (id: string) => (await page.request.get(`/api/v1/audio/${id}/file`)).body();
  await page.goto("/sfx");
  await page.getByLabel("Audio files").setInputFiles([
    { name: "leaves-rustling.wav", mimeType: "audio/wav", buffer: await file(clips.items[0].id) },
    { name: "whoosh.wav", mimeType: "audio/wav", buffer: await file(clips.items[1].id) },
  ]);
  await expect(page.getByText("2 files added")).toBeVisible();
  await expect(page.getByText("2 files added")).toBeHidden({ timeout: 10_000 });
  await shot("sound-effects");

  await page.goto(`/editor?source=${clips.items[3].id}`);
  await page.getByRole("textbox", { name: "Start time" }).fill("1.2");
  await page.getByRole("textbox", { name: "End time" }).fill("6.4");
  await page.getByLabel("Fade in").fill("0.8");
  await page.getByLabel("Fade out").fill("1.5");
  await shot("editor");

  for (const [name, url] of Object.entries({ overview: "/", voices: "/voices", library: "/library" })) {
    await page.goto(url);
    await shot(name);
  }
});
