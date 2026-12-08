import { execFile } from "node:child_process";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const runPython = promisify(execFile);
const script = fileURLToPath(new URL("./vision-check.py", import.meta.url));

// 配置文件与原始帧由部署者提供。HTTP 请求只提供批次号，不能指定本机文件路径。
export async function reviewBatchFrame(batchId) {
  const model = process.env.VISION_MODEL_PATH;
  const manifest = process.env.VISION_FRAME_MANIFEST;
  if (!model && !manifest) return null;
  if (!model || !manifest) return { status: "unavailable", reason: "本地视觉权重或原图清单未配置" };

  try {
    const frames = JSON.parse(await readFile(manifest, "utf8"));
    const image = Object.hasOwn(frames, batchId) ? frames[batchId] : undefined;
    if (typeof image !== "string" || !image.trim()) {
      return { status: "unavailable", reason: "缺少与该批次匹配的原始帧" };
    }
    const { stdout } = await runPython(process.env.PYTHON || "python3", [
      script, "--weights", path.resolve(model), "--image", path.resolve(path.dirname(manifest), image),
      "--min-confidence", process.env.VISION_MIN_CONFIDENCE || "0.7"
    ], { timeout: 30_000 });
    const prediction = JSON.parse(stdout);
    if (!["NORMAL", "DRY", "WET"].includes(prediction.label) || !Number.isFinite(prediction.confidence)) {
      return { status: "unavailable", reason: "本地模型返回无效分类" };
    }
    return { status: "inferred", ...prediction };
  } catch {
    return { status: "unavailable", reason: "本地原帧推理失败，请核对权重、帧清单和推理依赖" };
  }
}
