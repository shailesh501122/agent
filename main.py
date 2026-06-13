import argparse
import json
from datetime import datetime

import config
import data_fetcher
import script_generator
import voiceover
import video_renderer
import youtube_uploader


def run(upload=False):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    workdir = config.OUTPUT_DIR / stamp
    workdir.mkdir(parents=True)

    print("[1/5] Getting content seed...")
    seed = data_fetcher.get_content_seed()
    print(f"      type={seed['type']}")

    print("[2/5] Generating script with Claude...")
    script = script_generator.generate_script(seed)
    script["seed_type"] = seed.get("type", "unknown")
    (workdir / "script.json").write_text(json.dumps(script, indent=2))
    print(f"      title: {script['title']}")

    print("[3/5] Generating voiceover...")
    scene_audio = voiceover.generate_voiceovers(script, workdir)
    total = sum(a["duration"] for a in scene_audio)
    print(f"      {len(scene_audio)} scenes, {total:.1f}s total")

    print("[4/5] Rendering video...")
    out_path = workdir / "short.mp4"
    video_renderer.render_video(script, scene_audio, workdir, out_path)
    print(f"      saved: {out_path}")

    if upload:
        print("[5/5] Uploading to YouTube...")
        youtube_uploader.upload_to_youtube(out_path, script)
    else:
        print("[5/5] Upload skipped (use --upload). Video is ready for review.")

    return out_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Football Shorts Agent")
    parser.add_argument("--upload", action="store_true",
                        help="upload to YouTube after rendering")
    parser.add_argument("--count", type=int, default=1,
                        help="number of shorts to generate")
    args = parser.parse_args()

    for _ in range(args.count):
        run(upload=args.upload)
